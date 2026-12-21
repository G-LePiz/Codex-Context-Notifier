"""Read local Codex token counters on demand. No persistent cache or transcript output."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
import hashlib
from functools import lru_cache
import json
import mmap
import os
from pathlib import Path
import re
import time
import sqlite3
import runpy
from uuid import UUID

MAX_RECORD = 256 * 1024
TOKENS = re.compile(rb'"(?:token_count|context_compacted|compacted|turn_context|task_started)"')
COMPACT = re.compile(rb'^\s*\{\s*"timestamp"\s*:\s*"([^"]+)"\s*,\s*(?:"ordinal"\s*:\s*\d+\s*,\s*)?"type"\s*:\s*(?:"compacted"|"event_msg"\s*,\s*"payload"\s*:\s*\{\s*"type"\s*:\s*"context_compacted")')
MARK = object()
FIELDS = ("total_tokens", "input_tokens", "output_tokens", "cached_input_tokens", "reasoning_output_tokens")


class Reading(list):
    context = None


def token_events(stream):
    """Scan fixed file length; don't materialize tool output or half-written final lines."""
    if not os.fstat(stream.fileno()).st_size:
        return
    with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as buf:
        yield from scan(buf)


def scan(buf, context=None):
    last_end = -1
    for match in TOKENS.finditer(buf):
        pos = match.start()
        if pos <= last_end:
            continue
        start = buf.rfind(b"\n", max(0, pos-1024), pos)+1
        if not start and pos > 1024:
            continue
        if match[0] in (b'"turn_context"', b'"task_started"'):
            end = buf.find(b"\n",match.end(),match.end()+MAX_RECORD)
            if end < 0:
                context = None
                continue
            try:
                item = json.loads(buf[start:end])
                payload = item["payload"]
                if item["type"] == "turn_context":
                    context = None
                    family = str(payload.get("model","")).lower().split("-")[-1].title()
                    effort = str(payload.get("effort") or "").lower()
                    context = (payload.get("turn_id"),
                               family if family in ("Terra","Sol","Astra","Luna") else "미확인",
                               "XHigh" if effort=="xhigh" else effort.title() if effort in
                               ("none","minimal","low","medium","high","max") else "미확인")
                elif item["type"] == "event_msg" and payload.get("type")=="task_started":
                    context = None
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                context = None
            continue
        if match[0] != b'"token_count"':
            header = COMPACT.match(buf[start:match.end()])
            try:
                if header:
                    # Full compacted payloads can exceed MAX_RECORD.
                    if buf.find(b"\n",match.end()) < 0:
                        continue
                    stamp = datetime.fromisoformat(header[1].decode())
                else:
                    # Smaller records can store type before timestamp.
                    end = buf.find(b"\n",match.end(),match.end()+MAX_RECORD)
                    if end<0:
                        continue
                    item = json.loads(buf[start:end])
                    if item["type"]!="compacted" and not (
                        item["type"]=="event_msg" and item["payload"]["type"]=="context_compacted"
                    ):
                        continue
                    stamp = datetime.fromisoformat(item["timestamp"])
                if stamp.tzinfo:
                    yield stamp.timestamp(), MARK
            except (KeyError,TypeError,ValueError,RecursionError,OverflowError,OSError):
                pass
            continue
        end = buf.find(b"\n", match.end(), match.end()+MAX_RECORD)
        if end < 0:
            continue
        last_end = end
        if b'"event_msg"' not in buf[start:pos]:
            continue
        try:
            item = json.loads(buf[start:end])
            payload = item["payload"]
            if item["type"] != "event_msg" or payload["type"] != "token_count":
                continue
            stamp = datetime.fromisoformat(item["timestamp"])
            if stamp.tzinfo is None:
                continue
            info = payload.get("info")
            if isinstance(info,dict):
                info["_context"] = context
            yield stamp.timestamp(), info
        except (KeyError, TypeError, ValueError, RecursionError, OverflowError, OSError):
            continue
    return context


@lru_cache(maxsize=1)
def decoder():
    # Cache only the module, never transcripts, usage data or account state.
    return runpy.run_path(str(Path(__file__).with_name("zstd_reader.py")))["blocks"]


def compressed_events(stream,sid):
    # Keep a bounded tail between blocks. Only commit verified, complete streams.
    tail = b""
    context = None
    first = True
    skipping = False
    for block in decoder()(stream):
        if skipping:
            _,sep,block = block.partition(b"\n")
            if not sep:
                continue
            skipping = False
        buf = tail+block
        end = buf.rfind(b"\n")+1
        if first and end:
            meta = json.loads(buf[:buf.index(b"\n")])
            if meta["type"]!="session_meta" or meta["payload"]["id"]!=sid:
                raise ValueError()
            first = False
        if end:
            context = yield from scan(buf[:end],context)
        tail = buf[end:]
        if len(tail)>MAX_RECORD:
            if first:
                raise ValueError()
            if COMPACT.match(tail):
                context = yield from scan(tail[:1024]+b"\n",context)
            elif b'"turn_context"' in tail[:1024] or b'"task_started"' in tail[:1024]:
                context = None
            skipping = True
            tail = b""
    if first or tail.strip() or skipping:
        raise ValueError("Incomplete rollout")



def amount(obj, key):
    value = obj.get(key) if isinstance(obj,dict) else None
    return value if type(value) is int and 0 <= value < 2**63 else None


def samples(events, start, end, created, issues):
    previous = prior_size = pending = None
    for timestamp, info in events:
        if info is MARK:
            if pending is None and max(start,created-1) <= timestamp <= end:
                pending = datetime.fromtimestamp(timestamp)
            continue
        if not isinstance(info,dict):
            continue
        total = amount(info.get("total_token_usage"),"total_tokens")
        last = info.get("last_token_usage")
        before = previous
        if total is not None:
            previous = total
        # Prior samples establish the baseline even across a local date boundary.
        if timestamp < created-1 or timestamp > end:
            continue
        if total is not None and total == before:
            if timestamp >= start:
                issues["duplicates"] += 1
            continue
        if timestamp < start:
            prior_size = amount(last,"total_tokens")
            continue
        if not amount(last,"total_tokens") or total is None:
            prior_size = None
            issues["skipped"] += 1
            continue
        values = Reading(amount(last,key) for key in FIELDS)
        values.context = info.get("_context")
        if pending is not None:
            # Associate adjacent readings with the marker date, even across midnight.
            yield pending, {"before":prior_size, "after":values[0]}
            pending = None
        prior_size = values[0]
        # Never attribute a gap or an inherited cumulative balance to a single request.
        if total-(before or 0) != values[0]:
            issues["discontinuities"] += 1
        yield datetime.fromtimestamp(timestamp), values
    if pending is not None:
        yield pending, {"before":prior_size, "after":None}


class AccountError(ValueError):
    pass


def main_threads(db):
    """Use identical exclusions for account evidence and usage totals."""
    columns = {r[1] for r in db.execute("PRAGMA table_info(threads)")}
    conditions = []
    if "source" in columns:
        conditions.append("coalesce(source,'') NOT LIKE '%subagent%'")
    if "attached_thread_parent_id" in columns:
        conditions.append("attached_thread_parent_id IS NULL")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='thread_spawn_edges'").fetchone():
        conditions.append("id NOT IN (SELECT child_thread_id FROM thread_spawn_edges WHERE child_thread_id IS NOT NULL)")
    return columns, " AND ".join(conditions) or "1"


def resolve_owner(db,recent,screen,sid,automatic,coverage=None,condition=None):
    """A screen or pin never establishes ownership by itself."""
    if not recent:
        raise AccountError("최근 입력 기록이 없습니다. 로컬 채팅에서 메시지를 보낸 뒤 다시 열어 주세요.")
    if condition is None:
        _,condition = main_threads(db)
    keys = list(dict.fromkeys(recent + ([screen] if screen else [])))
    marks = ",".join("?" for _ in keys)
    rows = {r[0]:r[1:] for r in db.execute(
        f"SELECT id,creator_account_id,creator_user_id,archived FROM threads WHERE id IN ({marks}) AND {condition}",keys)}
    found = [(i,rows[k]) for i,k in enumerate(recent) if k in rows]
    if not found:
        raise AccountError("최근 입력과 일치하는 로컬 대화가 없습니다. 열린 채팅에서 다시 입력해 주세요.")
    skipped,first = found[0]
    owner = first[:2]
    if not all(owner):
        raise AccountError("최근 대화의 계정 또는 사용자 정보가 불완전합니다. 계정을 확인해 주세요.")
    active = rows.get(screen)
    if active and (not all(active[:2]) or active[:2]!=owner):
        raise AccountError("화면과 최근 입력의 계정 또는 사용자가 다릅니다. 현재 계정에서 다시 입력하세요.")
    evidence = 0
    if skipped:
        if screen:
            if not active or active[2]!=0:
                raise AccountError("화면의 계정을 확인할 수 없습니다. 보관되지 않은 로컬 채팅을 열고 다시 시도하세요.")
        else:
            # With no route, never vote across accounts or reuse an archived
            # conversation, repeated ID or child thread as independent evidence.
            known = {k:rows[k] for k in recent if k in rows}
            if any(r[:2]!=owner for r in known.values()):
                raise AccountError("최근 대화의 계정 또는 사용자가 일치하지 않습니다. 현재 로컬 채팅에서 다시 입력하세요.")
            evidence = sum(r[2]==0 for r in known.values())
            if evidence<2:
                raise AccountError("화면 경로가 없고 계정을 대조할 대화가 부족합니다. 현재 로컬 채팅에서 다시 입력하세요.")
    if not automatic:
        pinned = rows.get(sid)
        if sid not in recent or not pinned or pinned[2]!=0 or pinned[:2]!=owner:
            raise AccountError("고정한 대화와 최근 입력의 계정을 함께 확인할 수 없습니다. 자동 선택으로 다시 시도하세요.")
    if coverage is not None:
        coverage.update(accountSkipped=skipped,accountEvidence=evidence)
    return owner,skipped


def sources(policy,home,data,sid,automatic,screen=None,coverage=None):
    return account_snapshot(policy,home,data,sid,automatic,screen,coverage)[1]


def account_snapshot(policy,home,data,sid,automatic,screen=None,coverage=None,*,verify_only=False):
    state = policy["latest_store"](home,"state")
    if not state or (not automatic and not sid):
        raise ValueError("Missing account anchor")
    with closing(policy["readonly"](data/"notifications.sqlite3")) as log, closing(policy["readonly"](state)) as db:
        db.execute("BEGIN")
        recent = [r[0] for r in log.execute("SELECT session FROM tray_recent ORDER BY rowid DESC LIMIT 32")]
        columns,condition = main_threads(db)
        owner,_ = resolve_owner(db,recent,screen,sid,automatic,coverage,condition)
        if verify_only:
            return owner
        title = "title" if "title" in columns else "NULL"
        rows = db.execute(f"""SELECT id,cwd,rollout_path,created_at,archived,{title} FROM threads
            WHERE creator_account_id=? AND creator_user_id=? AND {condition}""",owner).fetchall()
        return owner,rows


def project_path(cwd):
    return os.path.normcase(os.path.normpath(cwd.removeprefix("\\\\?\\"))) if cwd and os.path.isabs(cwd) else ""


def collect(core,home,rows,now,issues):
    # Include the previous calendar month and the comparison for a rolling 30 days.
    start = datetime.fromtimestamp(now).date()-timedelta(days=61)
    midnight = datetime.combine(start,datetime.min.time()).timestamp()
    roots = [(home/name).resolve() for name in ("sessions","archived_sessions")]
    for sid,cwd,raw,created,_,_ in rows:
        try:
            if not raw or str(UUID(sid))!=sid:
                raise ValueError()
            path = core["local_path"](raw)
            if not any(path.is_relative_to(root) for root in roots) or not path.name.endswith((".jsonl",".jsonl.zst")):
                raise ValueError()
            packed = path.name.endswith(".jsonl.zst")
            if packed:
                path = path.with_suffix("")
            if not path.name.endswith(sid+".jsonl") and not re.search(re.escape(sid)+r"_[0-9a-f-]{36}\.jsonl$",path.name):
                raise ValueError()
            project = project_path(cwd)
            def readings(events):
                for stamp,values in samples(events,midnight,now,created or 0,issues):
                    yield project,sid,stamp,values
            if packed or not path.exists():
                source = path.with_suffix(".jsonl.zst")
                if source.resolve()!=source or not source.is_file():
                    raise ValueError()
                with source.open("rb") as stream:
                    events = list(compressed_events(stream,sid))
                yield from readings(events)
                issues["compressed"] += 1
            else:
                with path.open("rb") as stream:
                    if not path.name.endswith(sid+".jsonl"):
                        meta=json.loads(stream.readline(MAX_RECORD))
                        if meta["type"]!="session_meta" or meta["payload"]["id"]!=sid:
                            raise ValueError()
                        stream.seek(0)
                    yield from readings(token_events(stream))
            issues["files"] += 1
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,OverflowError,AttributeError):
            issues["unavailable"] += 1


def past_choices(policy, data, now):
    try:
        with closing(policy["readonly"](data/"notifications.sqlite3")) as db:
            return dict(db.execute("SELECT turn_hash,choice FROM recommendation_log WHERE stamp BETWEEN ? AND ?",
                                   (now-31*86400,now)))
    except sqlite3.Error:
        return {}


def performance_records(policy, data, now):
    """Use the completion stamp for recent-N ordering, including legacy rows."""
    try:
        with closing(policy["readonly"](data/"notifications.sqlite3")) as db:
            has_metrics = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recommendation_metrics'").fetchone()
            fields = "m.version,m.baseline,m.task" if has_metrics else "NULL,NULL,NULL"
            join = " LEFT JOIN recommendation_metrics m USING(turn_hash)" if has_metrics else ""
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='recommendation_routes'").fetchone():
                fields += ",r.origin,r.writer"
                join += " LEFT JOIN recommendation_routes r USING(turn_hash)"
            else:
                fields += ",NULL,NULL"
            sql = ("SELECT l.turn_hash,l.stamp,l.rowid,"+fields+" FROM recommendation_log l"+join+
                   " WHERE l.stamp BETWEEN ? AND ?")
            return {key: (stamp,seq,version,baseline,task,origin,writer)
                    for key,stamp,seq,version,baseline,task,origin,writer in db.execute(sql,(now-31*86400,now))}
    except sqlite3.Error:
        return {}


def rate(hits, count):
    return f"{hits/count:.1%} ({hits}/{count})" if count else "집계 대기"


MODEL_ORDER = ("Terra","Sol","Astra")
EFFORT_ORDER = ("None","Minimal","Low","Medium","High","XHigh","Max")


def performance(rows):
    if not rows:
        return []
    versions, tasks = defaultdict(list), defaultdict(list)
    recent, paired = [], []
    effects = defaultdict(list)
    models = efforts = 0
    transitions = defaultdict(list)
    axes = {"모델":[0,0],"추론":[0,0]}
    origins, writers = defaultdict(int), defaultdict(int)
    for record, actual, target in rows:
        stamp,seq,version,baseline,task = record[:5]
        if len(record)==7:
            origins[record[5]] += 1
            writers[record[6]] += 1
        model,effort = actual.split()
        target_model,target_effort = target.split()
        model_hit, effort_hit = model == target_model, effort == target_effort
        models += model_hit
        efforts += effort_hit
        same = actual == target
        if not isinstance(version,str) or not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){2}",version):
            version = None
        versions[version].append(same)
        if task in ("요약·편집","설명","검증","개발","오류 해결","분석","일반"):
            tasks[task].append((same,model_hit,effort_hit))
            for axis,order,used,recommended in (("모델",MODEL_ORDER,model,target_model),
                                                  ("추론",EFFORT_ORDER,effort,target_effort)):
                delta = order.index(used)-order.index(recommended)
                if delta:
                    direction = "높음" if delta>0 else "낮음"
                    transitions[task,axis,direction].append(abs(delta))
        recent.append((stamp,seq,same))
        if isinstance(baseline,str) and re.fullmatch(r"(Terra|Sol|Astra) (Low|Medium|High)",baseline):
            paired.append((baseline==actual,same,baseline!=target))
            initial_model,initial_effort = baseline.split()
            axes["모델"][0] += initial_model == model
            axes["모델"][1] += model_hit
            axes["추론"][0] += initial_effort == effort
            axes["추론"][1] += effort_hit
            if version:
                effects[version].append(paired[-1])
    n = len(rows)
    lines = [f"모델 {rate(models,n)} · 추론 {rate(efforts,n)}",
             f"모델 불일치 {n-models}건 · 추론 불일치 {n-efforts}건 (중복 가능)",
             "버전별 추천 일치율"]
    previous = None
    for version in sorted((v for v in versions if v),key=lambda v:tuple(map(int,v.split(".")))):
        samples = versions[version]
        pct = 100*sum(samples)/len(samples)
        change = "" if previous is None else f" · 이전 대비 {pct-previous:+.1f}%p"
        lines.append(f"v{version}  {rate(sum(samples),len(samples))}"+change)
        if effects[version]:
            pairs = effects[version]
            lines.append(f"  개인화 {len(pairs)}건 · {sum(a for a,b,c in pairs)/len(pairs):.1%} → {sum(b for a,b,c in pairs)/len(pairs):.1%}")
        previous = pct
    if None in versions:
        legacy = versions[None]
        lines.append(f"버전 미상  {rate(sum(legacy),len(legacy))} · 버전 간 비교 제외")
        if previous is not None:
            lines.append(f"최신 표시 버전과 미상 기록의 차이 {previous-100*sum(legacy)/len(legacy):+.1f}%p")
    if len(versions)-int(None in versions)<2:
        lines.append("버전이 확인된 두 그룹이 쌓이면 차이를 표시합니다.")
    traced = writers["stop"]+writers["tray"]
    if traced:
        lines.extend(["추천 경로 · 비교 대상 기준",
                      f"입력 훅 {origins['submit']} · 도구 훅 복구 {origins['tool']} · 종료 훅 복구 {origins['stop']} · 트레이 복구 {origins['tray']}",
                      f"저장 경로  종료 훅 {writers['stop']} · 트레이 {writers['tray']} · 미기록 {n-traced}"])
    lines.append("개인화 보정 효과")
    if paired:
        before = sum(a for a,b,c in paired)
        after = sum(b for a,b,c in paired)
        count = len(paired)
        gain = sum(not a and b for a,b,c in paired)
        loss = sum(a and not b for a,b,c in paired)
        changed = sum(c for a,b,c in paired)
        lines.extend([f"보정 전 {rate(before,count)} → 최종 {rate(after,count)}",
                      f"일치율 변화 {(after-before)*100/count:+.1f}%p · 설정 변경 {changed}건",
                      f"불일치 → 일치 {gain}건 · 일치 → 불일치 {loss}건",
                      f"동일 요청 {count}건 비교 · 보정 전 기록 없음 {n-count}건 제외"])
        for axis,(old,new) in axes.items():
            lines.append(f"{axis} 보정 전 {rate(old,count)} → 최종 {rate(new,count)}")
    else:
        lines.append("집계 대기 · 개인화가 켜진 상태에서 완료한 새 요청부터 비교합니다.")
    lines.append("최근 완료 요청")
    recency = [same for _,_,same in sorted(recent,reverse=True)]
    for limit in (10,50,100):
        lines.append(f"최근 {limit}건  {rate(sum(recency[:limit]),limit)}" if n>=limit else
                     f"최근 {limit}건  표본 부족 ({n}/{limit})")
    if tasks:
        lines.append("작업별 추천 일치율")
        for task,samples in sorted(tasks.items()):
            count = len(samples)
            both,model_count,effort_count = map(sum,zip(*samples))
            lines.append(f"{task}  {rate(both,count)} · 모델 {model_count/count:.1%} · 추론 {effort_count/count:.1%}")
        repeated = [(key,deltas) for key,deltas in transitions.items() if len(deltas)>=2]
        if repeated:
            lines.append("작업별 반복 불일치")
            for (task,axis,direction),deltas in sorted(repeated,key=lambda r:(-len(r[1]),r[0])):
                lines.append(f"{task} · {axis}이 추천보다 {direction} {len(deltas)}건 · 평균 {sum(deltas)/len(deltas):.1f}단계")
            lines.append("같은 방향으로 두 번 이상 차이 난 설정입니다. 모델과 추론에 같은 요청이 포함될 수 있습니다.")
    lines.append("10건 미만은 참고용입니다. 일치율은 실제 사용 설정을 기준으로 합니다.")
    return lines


class Routing:
    def __init__(self):
        self.models = defaultdict(int)
        self.efforts = defaultdict(int)
        self.seen = set()
        self.results = {}
        self.conflicts = set()
        self.candidates = defaultdict(int)
        self.incomplete = set()
        self.missing = 0

    def add(self, values, key, target, record=None):
        _, model, effort = getattr(values,"context",None) or (None,"미확인","미확인")
        self.models[model] += values[0]
        self.efforts[effort] += values[0]
        if not key:
            return
        self.seen.add(key)
        if not target:
            return
        parts = target.split() if isinstance(target,str) else ()
        if (len(parts)!=2 or parts[0] not in MODEL_ORDER or parts[1] not in EFFORT_ORDER
                or model not in MODEL_ORDER or effort not in EFFORT_ORDER):
            self.conflicts.add(key)
            return
        # Score one complete setting per turn, regardless of how many token
        # events it generated. Never cherry-pick one side of a changed setting.
        row = (record or (0,0,None,None,None),model+" "+effort," ".join(parts))
        if self.results.setdefault(key,row)[1:] != row[1:]:
            self.conflicts.add(key)
        if model==parts[0] and EFFORT_ORDER.index(effort)>EFFORT_ORDER.index(parts[1]):
            reasoning,output = values[4],values[2]
            if (type(reasoning) is not int or type(output) is not int
                    or not 0 <= reasoning <= output <= values[0]):
                self.missing += 1
                self.incomplete.add(key)
            else:
                self.candidates[key] += reasoning

    def view(self):
        results = [row for key,row in self.results.items() if key not in self.conflicts]
        same = higher = lower = mixed = 0
        model_matches = effort_matches = 0
        for _,actual,target in results:
            model,effort = actual.split()
            wanted,level = target.split()
            a = MODEL_ORDER.index(model)-MODEL_ORDER.index(wanted)
            b = EFFORT_ORDER.index(effort)-EFFORT_ORDER.index(level)
            model_matches += a == 0
            effort_matches += b == 0
            if a*b<0:
                mixed += 1
            elif a>0 or b>0:
                higher += 1
            elif a<0 or b<0:
                lower += 1
            else:
                same += 1
        compared = len(results)
        valid = self.candidates.keys() - self.conflicts - self.incomplete
        excluded = len(self.candidates.keys() | self.incomplete)-len(valid)
        eligible = sum(self.candidates[key] for key in valid)
        total = sum(self.models.values())
        def shares(counts):
            total = sum(counts.values())
            return [dict(name=k,tokens=v,pct=round(100*v/total,1))
                    for k,v in sorted(counts.items(),key=lambda item:-item[1]) if v]
        return dict(models=shares(self.models), efforts=shares(self.efforts), turns=len(self.seen),
                    modelMatches=model_matches, effortMatches=effort_matches,
                    compared=compared, same=same, higher=higher, lower=lower, mixed=mixed,
                    matchPct=round(100*same/compared,1) if compared else None,
                    performance=performance(results), eligible=eligible, missing=self.missing,
                    eligibleTurns=len(valid), excludedTurns=excluded,
                    eligiblePct=round(100*eligible/total,2) if total else 0.0,
                    scenario=[(eligible*n+50)//100 for n in (10,25)] if eligible else None)


class Totals:
    def __init__(self, size):
        self.bars = [0]*size
        self.values = [0]*len(FIELDS)
        self.chats = defaultdict(int)
        self.compacts = self.pairs = self.difference = 0
        self.requests = 0

    def add(self,sid,index,values):
        if isinstance(values,dict):
            self.compacts += 1
            if values["before"] and values["after"]:
                self.pairs += 1
                self.difference += values["after"] - values["before"]
            return
        self.chats[sid] += values[0]
        self.requests += 1
        self.bars[index] += values[0]
        for i,value in enumerate(values):
            if value is None:
                self.values[i] = None
            elif self.values[i] is not None:
                self.values[i] += value

    def view(self,name,key=None):
        total,inputs,_,cached,_ = self.values
        top = max(self.chats,key=self.chats.get,default=None)
        efficiency = dict(cachePct=round(100*cached/inputs,1) if inputs and cached is not None and cached<=inputs else None,
                          average=round(total/self.requests) if self.requests else None,
                          busiest=top[-6:] if top else None, peak=self.chats.get(top),
                          compactions=self.compacts, pairs=self.pairs,
                          meanChange=round(self.difference/self.pairs) if self.pairs else None)
        return dict(efficiency=efficiency,label=name,projectKey=key,bars=self.bars,values=self.values,chats=len(self.chats),requests=self.requests)


def comparison_windows(periods,clock):
    windows = []
    for i,(first,last,size) in enumerate(periods):
        prior = first-timedelta(days=(1,7,7,7,30,1)[i])
        if i==5:
            prior = prior.replace(day=1)
        end = prior+(last-first)
        # A short previous month cannot supply a matching day. Avoid overlapping windows.
        if end>=first:
            windows.append(None)
            continue
        cutoff = datetime.max.time() if i==3 else clock.time()
        windows.append((prior,datetime.combine(end,cutoff)))
    return windows


def delta(current,previous,points=False):
    if current is None or previous is None or (not points and previous==0):
        return "—"
    if points:
        return f"{current-previous:+.1f}%p"
    return f"{(current-previous)*100/previous:+.1f}%"


def insights(view,previous,window,current_rows,old_rows,labels):
    total = view["values"][0]
    e = view["efficiency"]
    prior = previous.view("") if previous and previous.requests else None
    compare = []
    if prior and view["requests"]:
        old = prior["efficiency"]
        for label,a,b,unit in (("처리 토큰",total,prior["values"][0],""),
                               ("캐시 입력",e["cachePct"],old["cachePct"],"%"),
                               ("기록당 평균",e["average"],old["average"],""),
                               ("압축",e["compactions"],old["compactions"],"회")):
            if a is None or b is None:
                compare.append(label+" · 기록 부족")
            else:
                compare.append(f"{label}  {b:,}{unit} → {a:,}{unit}  ({delta(a,b,unit=='%')})")
    else:
        compare.append("같은 길이의 비교 기록이 부족합니다.")
    ranking, candidates = [], []
    for sid,chat in sorted(current_rows.items(),key=lambda pair:(-pair[1].values[0],pair[0])):
        if not chat.requests:
            continue
        archived,title = labels[sid]
        amount = chat.values[0]
        previous_chat = old_rows.get(sid)
        score = chat.view("")["efficiency"]
        change = delta(amount,previous_chat.values[0] if previous_chat else None)
        handoff = not archived and chat.compacts>=3
        code = "…"+sid[-6:]
        if handoff:
            candidates.append((chat.compacts,code))
        if len(ranking)<5:
            ranking.append(dict(code=code,title=" ".join(str(title or "").split())[:80],
                                tokens=amount,share=round(100*amount/total,1),trend=change,
                                cachePct=score["cachePct"],average=score["average"],
                                compactions=chat.compacts,handoff=handoff,archived=bool(archived)))
    tips = []
    if total:
        if candidates:
            ids = ", ".join(f"{code} ({count}회)" for count,code in sorted(candidates,reverse=True)[:3])
            tips.append(f"인수인계 후보 · {ids}. 작업이 길어졌다면 해당 채팅에서 ‘작업 인수인계’, 새 채팅에서 ‘이전 작업 이어가기’를 입력하세요.")
        if ranking and view["chats"]>1 and ranking[0]["share"]>=40:
            tips.append(f'사용 집중 · {ranking[0]["code"]}에 {ranking[0]["share"]}%가 집중됐습니다. 독립 작업은 분리할지 검토하세요.')
        if prior and e["average"]>=1.5*prior["efficiency"]["average"] and view["requests"]>=5:
            tips.append("기록당 처리량 증가 · 반복 첨부나 긴 도구 출력이 있었는지 확인하세요.")
        cache = e["cachePct"]
        old_cache = prior["efficiency"]["cachePct"] if prior else None
        if cache is not None and old_cache is not None and old_cache-cache>=15:
            tips.append("캐시 비율 하락 · 반복 요청의 공통 지시나 첨부가 자주 바뀌었는지 확인하세요.")
        elif cache is not None and cache>=90:
            tips.append("캐시 재사용이 높습니다. 반복 입력을 줄일 때 캐시되지 않은 부분부터 살펴보세요.")
    baseline = f'{window[0]:%Y-%m-%d} ~ {window[1]:%m-%d %H:%M}' if window else "이전 달에 같은 날짜 없음"
    view["analysis"] = dict(baseline=baseline,comparison=compare,ranking=ranking,
                            tips=tips or ["추천할 패턴이 없거나 기록이 부족합니다."])


def report(core,home,data,sid,now=None,automatic=False):
    now = time.time() if now is None else now
    today = datetime.fromtimestamp(now).date()
    monday = today-timedelta(days=today.weekday())
    issues = dict(files=0,compressed=0,unavailable=0,duplicates=0,discontinuities=0,skipped=0)
    try:
        screen = core["screen_thread"](home) if "screen_thread" in core else None
        owner,rows = account_snapshot(core["archive"],home,data,sid,automatic,screen,issues)
    except AccountError as exc:
        return {"error":str(exc)}
    except (ValueError,sqlite3.Error):
        return {"error":"최근 채팅에서 계정을 확인한 후 다시 열어 주세요."}
    periods = [(today,today,24),(today-timedelta(days=6),today,7),
               (monday,today,today.weekday()+1),(monday-timedelta(days=7),monday-timedelta(days=1),7),
               (today-timedelta(days=29),today,30),(today.replace(day=1),today,today.day)]
    windows = comparison_windows(periods,datetime.fromtimestamp(now))
    labels = {r[0]:r[-2:] for r in rows}
    groups = [defaultdict(lambda n=n:Totals(n)) for _,_,n in periods]
    prior = [defaultdict(lambda:Totals(1)) for _ in periods]
    chats = [defaultdict(dict) for _ in periods]
    old_chats = [defaultdict(dict) for _ in periods]
    choices = past_choices(core["archive"], data, now)
    metrics = performance_records(core["archive"],data,now)
    routing = [defaultdict(Routing) for _ in periods]
    for project,key,stamp,values in collect(core,home,rows,now,issues):
        context = getattr(values,"context",None)
        turn = core["turn_key"](key,context[0]) if context and "turn_key" in core else None
        target = choices.get(turn)
        day = stamp.date()
        for i,(first,last,n) in enumerate(periods):
            if first<=day<=last:
                group,details = groups[i],chats[i]
                index = stamp.hour if i==0 else (day-first).days
                if not isinstance(values,dict):
                    routing[i][None].add(values,turn,target,metrics.get(turn))
                    routing[i][project].add(values,turn,target,metrics.get(turn))
            elif windows[i] and windows[i][0]<=day and stamp<=windows[i][1]:
                group,details = prior[i],old_chats[i]
                index = 0
            else:
                continue
            group[None].add(key,index,values)
            group[project].add(key,index,values)
            if key not in details[None]:
                details[project][key] = details[None][key] = Totals(1)
            details[None][key].add(key,0,values)
    reports=[]
    for i,((first,last,n),group) in enumerate(zip(periods,groups)):
        def build(scope,name,project_key=None):
            view = group[scope].view(name,project_key)
            view["routing"] = routing[i][scope].view()
            insights(view,prior[i].get(scope),windows[i],chats[i][scope],old_chats[i][scope],labels)
            return view
        overall = build(None,"전체 프로젝트")
        keys = sorted((p for p in group if p is not None),key=lambda p:(-group[p].values[0],p))
        names = [Path(p).name or p or "폴더 미지정" for p in keys]
        projects=[]
        for key,name in zip(keys,names):
            project_key = hashlib.sha256(key.encode()).hexdigest() if key else "unknown"
            if names.count(name)>1:
                name += " · "+project_key[-6:]
            projects.append(build(key,name,project_key))
        reports.append(dict(first=first.isoformat(),last=last.isoformat(),overall=overall,projects=projects))
    # A long scan must not return the previous account's data after a switch.
    try:
        screen = core["screen_thread"](home) if "screen_thread" in core else None
        current = account_snapshot(core["archive"],home,data,sid,automatic,screen,verify_only=True)
        if current != owner:
            raise AccountError("집계 중 계정 또는 사용자가 변경됐습니다. 통계를 다시 열어 주세요.")
    except AccountError as exc:
        return {"error":str(exc)}
    except (ValueError,sqlite3.Error):
        return {"error":"집계 후 계정을 다시 확인할 수 없습니다. 잠시 후 다시 시도하세요."}
    return dict(reports=reports,coverage=issues,checkedAt=datetime.fromtimestamp(now).strftime("%H:%M:%S"))


PERIODS = ("오늘","최근7일","이번주","지난주","최근30일","이번달")
WRAPPERS = (("```","```"),("``","``"),("`","`"),('"','"'),("'","'"),
            ("“","”"),("‘","’"),("「","」"),("『","』"),("**","**"),("__","__"))
LIST_ITEM = re.compile(r"^(?:[-*+•·]|\d{1,3}[.)])\s+")
QUERY = re.compile(
    r"(?:내가|내|나의)?(?P<period>오늘|최근7일|이번주|지난주|최근30일|이번달)?(?:의|동안|에)?"
    r"(?P<project>현재프로젝트|이프로젝트|프로젝트별|프로젝트)?(?:의|에서)?"
    r"(?:토큰(?:을|은)?)?(?:사용량(?:통계|리포트|분석)?|사용리포트|통계|(?:사용)?효율(?:성)?(?:분석)?"
    r"|얼마나(?:썼어|사용했어|썼는지|사용했는지|썼나요|사용했나요|썼을까))"
    r"(?:을|를|이|은|는)?(?:좀)?(?:(?:알려|보여|조회해|확인해|분석해|정리해)"
    r"(?:줘요?|주세요|줄래요?|주실수있나요|줄수있어|주라)|조회|확인|부탁해요?|얼마야|얼마인가요)?")


COMPARE = re.compile(r"(?:(?:지난주(?:와|랑|하고|대비)이번주|이번주(?:와|랑|하고)지난주)(?:토큰)?사용량|"
                     r"(?:이번주|지난주|오늘|이번달|최근7일|최근30일)(?:토큰)?사용량)(?:을|를)?비교(?:해줘|해주세요|해줄래)?")
ANALYSIS = re.compile(
    r"(?P<period>오늘|최근7일|이번주|지난주|최근30일|이번달)?"
    r"(?P<project>현재프로젝트|이프로젝트)?(?:에서|의)?"
    r"(?:(?P<rank>토큰(?:을)?(?:가장|제일)?많이(?:사용하는|쓴|쓰는|사용한)채팅(?:방)?|채팅(?:방)?별(?:토큰)?사용량(?:순위)?|토큰사용량순위)"
    r"|(?P<routing>모델별사용량|모델사용통계|추천성과|버전별추천일치율|개인화보정효과|추천일치율|절약효과분석|추론수준별사용량)"
    r"|(?P<tips>토큰(?:을)?낭비하는부분이있는지(?:분석)?|토큰(?:사용량)?(?:을)?줄이려면어떻게해야해|토큰(?:사용)?최적화(?:추천)?|토큰절약방법)"
    r"|(?P<handoff>새채팅으로넘어가는게좋은채팅(?:방)?|인수인계추천채팅(?:방)?|새채팅추천))"
    r"(?:을|를)?(?:좀)?(?:알려줘|보여줘|해줘|알려주세요|해주세요|보여주세요|추천해줘)?")


def query(command):
    # Unwrap a single copied question. Never search arbitrary prose for a command.
    text = command.strip()
    if len(text)>80:
        return None
    while text:
        text = text.rstrip("?!.,。！？").strip()
        item = LIST_ITEM.match(text)
        if item:
            text = text[item.end():].strip()
            continue
        for left,right in WRAPPERS:
            if text.startswith(left) and text.endswith(right) and len(text)>=len(left)+len(right):
                text = text[len(left):-len(right)].strip()
                break
        else:
            break
    text = re.sub(r"[ \t\u00a0\u3000]+","",text)
    if COMPARE.fullmatch(text):
        period = "이번주" if "이번주" in text else next(p for p in PERIODS if text.startswith(p))
        return PERIODS.index(period),None,"compare"
    analysis = ANALYSIS.fullmatch(text)
    if analysis:
        return PERIODS.index(analysis["period"] or "최근7일"),analysis["project"],analysis.lastgroup
    match = QUERY.fullmatch(text)
    if not match or not (match["period"] or match["project"] or "토큰" in text):
        return None
    if "얼마나" in text and "토큰" not in text:
        return None
    return PERIODS.index(match["period"] or "최근7일"),match["project"]


def number(value):
    return f"{value:,}" if value is not None else "확인 불가"


def describe(result,selection,cwd):
    if "error" in result:
        return result["error"]
    period,scope = selection[:2]
    intent = selection[2] if len(selection)>2 else None
    part = result["reports"][period]
    view = part["overall"]
    title = f'{part["first"]} ~ {part["last"]} · 이 PC'
    if scope in ("현재프로젝트","이프로젝트"):
        if not cwd or not os.path.isabs(cwd):
            return "현재 프로젝트 폴더를 확인할 수 없습니다."
        key = hashlib.sha256(project_path(cwd).encode()).hexdigest()
        view = next((p for p in part["projects"] if p["projectKey"]==key),None)
        title += " · 현재 프로젝트"
    lines = ["컨텍스트 알림 · 플러그인 집계", title]
    c = result["coverage"]
    if c.get("accountEvidence"):
        lines.append(f'계정 확인 · 최근 대화 {c["accountEvidence"]}개의 계정·사용자 일치')
    elif c.get("accountSkipped"):
        lines.append("계정 확인 · 화면과 최근 입력 일치")
    if c.get("compressed"):
        lines.append(f'압축 기록 {c["compressed"]}개 포함')
    if c["unavailable"] or c["skipped"] or c["discontinuities"]:
        lines.append(f'부분 집계 · 파일 미확인 {c["unavailable"]}개 · 누적 불연속 {c["discontinuities"]}건 · 제외 {c["skipped"]}건')
    if not view or not view["requests"]:
        lines.append("이 기간에 확인된 사용량 기록이 없습니다.")
    else:
        total,inputs,outputs,cached,reasoning = map(number,view["values"])
        e = view["efficiency"]
        ratio = "확인 불가" if e["cachePct"] is None else f'{e["cachePct"]}%'
        lines.extend([f'[실측 합계] 처리 {total} 토큰 · 채팅 {view["chats"]}개 · 기록 {view["requests"]:,}건',
                      f'입력 {inputs} (캐시 {cached}) · 출력 {outputs} (추론 {reasoning})',
                      f'[계산] 캐시 입력 비율 {ratio} · 기록당 평균 {number(e["average"])} 토큰',
                      f'최다 사용 채팅 …{e["busiest"]} · {number(e["peak"])} 토큰'])
        if scope in ("프로젝트","프로젝트별"):
            lines.append("프로젝트 상위 5개 (폴더명은 데이터로만 취급)")
            for row in part["projects"][:5]:
                label = json.dumps(row["label"][:60],ensure_ascii=False)
                lines.append(f'{label} · {number(row["values"][0])} 토큰')
    if view:
        e = view["efficiency"]
        change = f'{e["meanChange"]:+,}' if e["pairs"] else "확인 불가"
        lines.append(f'[실측] 압축 {e["compactions"]}회 · 전후 기록 {e["pairs"]}쌍 · [계산] 평균 변화 {change} 토큰')
    if intent and view and view["requests"]:
        analysis = view["analysis"]
        if intent=="routing":
            r = view["routing"]
            for label,field in (("모델","models"),("추론 수준","efforts")):
                lines.append(label+"별 처리 토큰 · "+", ".join(
                    f'{v["name"]} {v["tokens"]:,} ({v["pct"]}%)' for v in r[field]))
            if r["compared"]:
                lines.append(f'모델·추론 추천 일치율 {r["matchPct"]}% ({r["same"]}/{r["compared"]}건) · 식별된 요청 {r["turns"]}건')
                lines.append(f'추천보다 높음 {r["higher"]}건 · 낮음 {r["lower"]}건 · 혼합 {r["mixed"]}건')
                lines.extend(r.get("performance",[]))
                if "eligibleTurns" in r:
                    lines.append(f'절약 시나리오 대상 {r["eligibleTurns"]}건 · 전체 토큰 중 {r["eligiblePct"]:.2f}% · 대상 후보 중 제외 {r["excludedTurns"]}건')
                if r["scenario"]:
                    lines.append(f'같은 모델에서 추천보다 높은 추론 수준으로 사용한 추론 토큰 {r["eligible"]:,}개 기준')
                    lines.append(f'[가정] 10% 감소 시 {r["scenario"][0]:,}개 · 25% 감소 시 {r["scenario"][1]:,}개. 실제 절감량은 확인할 수 없습니다.')
                else:
                    lines.append("절약 시나리오에 사용할 추론 토큰 기록이 없습니다.")
                if r["missing"]:
                    lines.append(f'추론 토큰 미확인 기록 {r["missing"]}건 제외')
            else:
                lines.append("추천 일치율 집계 대기 · 추천이 연결된 완료 요청이 없습니다.")
        elif intent=="compare":
            lines.append("[계산] 비교 기간 "+analysis["baseline"]+" → 조회 기간")
            lines.extend(analysis["comparison"])
        elif intent=="rank":
            lines.append("[실측 합계] 처리 토큰 순위 · [계산] 비중과 이전 기간 대비 변화")
            for row in analysis["ranking"]:
                cache = "—" if row["cachePct"] is None else f'{row["cachePct"]}%'
                lines.append(f'{row["code"]} · {row["tokens"]:,} 토큰 · 압축 {row["compactions"]}회 · '
                             f'비중 {row["share"]}% · 변화 {row["trend"]} · 캐시 {cache} · 기록당 {row["average"]:,}')
        if intent in ("tips","handoff","rank"):
            tips = analysis["tips"]
            if intent=="handoff":
                tips = [s for s in tips if s.startswith("인수인계 후보")] or ["압축 3회 이상인 미보관 채팅이 없습니다."]
            lines.append("[추정] 최적화 제안 · 낭비 여부나 절감량은 확정할 수 없습니다.")
            lines.extend(tips)
    lines.append("기록은 모델 사용량 단위입니다. 압축 후 값에서 직전 값을 뺀 차이는 실제 비용 절감액을 의미하지 않습니다.")
    return "\n".join(lines)


def respond(home,data,event,selection):
    core = runpy.run_path(str(Path(__file__).resolve().parents[1]/"dashboard.py"))
    result = report(core,home,data,event["session_id"])
    return describe(result,selection,event.get("cwd"))
