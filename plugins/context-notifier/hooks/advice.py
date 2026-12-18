"""Bounded local intent parsing. Only categorical state leaves this module."""
import json
from datetime import datetime
from pathlib import Path
import re
import time

EDIT, NORMAL, REASON, DEEP, SIMPLE = range(5)  # Persisted codes, not a sort order.
CONTEXT_SECONDS = 6 * 3600

def request_text(prompt):
    # Long pastes often precede the actual request. Ignore quoted examples and code.
    text = prompt if len(prompt) <= 8192 else prompt[:3072] + "\n" + prompt[-5120:]
    text = re.sub(r"(?ms)^>[^\n]*|~~~.*?~~~|```.*?```", " ", text)
    # A quoted filename may still be an explicit change target.
    text = re.sub(r"\x60([\w./-]+\.\w{1,8})\x60", r" \1 ", text)
    text = re.sub(r'“[^”]*”|‘[^’]*’|"[^"\n]*"|`[^`\n]*`|「[^」]*」', " ", text)
    text = re.sub(r"(?<!\w)'[^'\n]+'(?![a-zA-Z])", " ", text)
    return " ".join(text.casefold().split())


def scope(text):
    """Count distinct explicit targets, not mentions in quoted code."""
    paths = re.findall(r"(?<![\w./-])[\w./-]+\.(?:pyw?|cs|xaml|tsx?|jsx?|java|xml|sql|html|css|json|toml|go|rs|vue|md)(?![a-z0-9])", text)
    if len(set(paths)) >= 2 or re.search(
            r"(?:여러|두|세|모든|전체|[2-9]\d*|1\d+)\s*(?:개(?:의)?\s*)?(?:파일|모듈|컴포넌트)|"
            r"(?:프론트엔드|클라이언트|화면).{0,16}(?:백엔드|서버|서비스)|"
            r"(?:multiple|both|several|all)\s+(?:files|modules)", text):
        return True
    return False


def recent_work(home, path, session):
    """Bounded, local-only evidence from the previous task. Return categories only."""
    if not path:
        return None
    try:
        file = Path(path).resolve()
        if (not file.is_relative_to((Path(home)/"sessions").resolve()) or
                session not in file.name or file.suffix != ".jsonl" or not file.is_file()):
            return None
        with file.open("rb") as f:
            if not file.name.endswith(session+".jsonl"):
                header = json.loads(f.readline(524288))
                if header.get("type") != "session_meta" or header["payload"].get("id") != session:
                    return None
            start = max(0, f.seek(0, 2)-524288)
            f.seek(start)
            lines = f.read(524288).split(b"\n")[int(start>0):-1]
        files, failed, resolved = set(), set(), set()
        now = time.time()
        active = False
        for line in reversed(lines):
            if b'"event_msg"' not in line[:128]:
                continue
            row = json.loads(line)
            event = row["payload"]
            kind = event.get("type")
            if kind == "task_started":
                if active:
                    break
                continue
            if kind in ("task_complete","turn_aborted"):
                if active:
                    break
                active = True
                continue
            if kind != "item_completed":
                continue
            item = event.get("item") or {}
            action = item.get("type")
            if action not in ("CommandExecution","FileChange"):
                continue
            when = datetime.fromisoformat(row["timestamp"])
            if not when.tzinfo or not 0 <= now-when.timestamp() <= CONTEXT_SECONDS:
                break
            active = True
            if action == "FileChange" and item.get("status") in ("completed","Completed"):
                changes = item.get("changes", [])
                if isinstance(changes, dict):
                    files.update(changes)
                for change in changes:
                    if isinstance(change, dict) and isinstance(change.get("path"), str):
                        files.add(change["path"])
            elif action == "CommandExecution":
                command = item.get("command")
                code = item.get("exit_code")
                if not isinstance(command,str) or not command.strip() or type(code) is not int:
                    continue
                key = (item.get("cwd"), command.strip())
                if code == 0:
                    resolved.add(key)
                elif key not in resolved:
                    if key in failed:
                        return "failed_runs"
                    failed.add(key)
        if len(files) >= 2:
            return "changed_files"
    except (OSError, TypeError, ValueError, AttributeError, KeyError, OverflowError, RecursionError, RuntimeError):
        return None


# Strip completed predicates, not the target or the next requested action.
# "수정한 파일" is background, while "수정한 뒤 확인" requests both actions.
_WORK = (r"(?:고도화|최적화|리팩[터토]링|디버깅|개선|개발|구현|변경|수정|추가|분석|"
         r"설계|검증|확인|테스트|적용|반영|설치|업데이트|배포|완료|마이그레이션)")
_COMPLETED = re.compile(
    _WORK + r"\s*(?:작업\s*)?[을를이가]?\s*(?:이미\s*)?(?:완료|진행)?"
    r"(?:마친|끝난|끝냈던|해\s*(?:둔|놓은|왔던|준)|했던|됐던|되었던|하였던|되어\s*있는|된|한|받은|"
    r"(?:했|됐|하였|되었)(?:습니다|어요|어|고|으니(?:까)?|으므로|다|지만|던)|완료된)"
    r"(?=\s|[,.!?]|$)(?!\s*(?:뒤|후|다음|다음에)(?:에|에는)?(?:\s|[,.!?]|$))")
_OUTCOME = re.compile(
    _WORK + r"\s*(?:작업\s*)?[이가]?\s*(?:(?:잘|정상적으로|제대로|이미)\s*)?"
    r"(?:완료)?(?:됐|되었|했|하였|되|하)(?:는지|었는지|였는지|었나|나|는가)")
_VERIFY = re.compile(r"(?:확인|점검|검증|테스트)(?:만|을|를)?\s*(?:해|바라|부탁|좀|[.!?]|$)|"
                     r"(?:는지|여부)(?:를)?\s*(?:봐\s*줘|알려\s*줘|체크해|[.?]|$)")
_RESULT = re.compile(r"정상|제대로|동작|작동|표시|실행|저장|반영|적용|결과|성공|통과|완료|여부|됐는지|되는지")


def requested_action(text):
    text = re.sub(_WORK + r"\s*(?:작업\s*)?[이가]?\s*(?:완료|끝)(?=[.,!]|$)", "완료", text)
    text = _OUTCOME.sub("결과가 맞는지", text)
    text = _COMPLETED.sub(" ", text)
    # A feature name is not an instruction to perform that operation.
    text = re.sub(_WORK + r"\s+(?=기능|버튼|메뉴|옵션|결과|내역|기록|보고서)", " ", text)
    return " ".join(text.split())


def operation(text):
    """Identify the requested action before acquiring the notification writer lock."""
    if not text:
        return "empty"

    # Match the requested operation rather than the subject of a report or feature name.
    edit = re.search(r"(?:요약|번역|축약|교정)(?:만|으로|을|를)?\s*(?:해|하|부탁|좀|[.!?]|$)|"
                     r"(?:오타|맞춤법|띄어쓰기)(?:만|를|을)?\s*(?:수정|고쳐|교정|검사|$)|"
                     r"(?:줄|문장|간단히|간단하게|짧게|업무일지).{0,16}정리|"
                     r"줄여\s*줘|더 짧게|간결하게 바꿔|^(?:please )?(?:summari[sz]e|translate|shorten|proofread|fix typos?)\b", text)
    verify = _VERIFY.search(text)
    check = verify or re.search(r"확인|검증|테스트|점검|맞는지|여부|실행됐|변경됐|"
                      r"\b(?:verify|check|validate|test)\b", text)
    technical = re.search(r"정합성|동시성|데드락|장애 원인|아키텍처|보안 검토|마이그레이션|"
                          r"트랜잭션|경합 조건|race condition|deadlock|root cause|architecture", text)
    diagnostic = re.search(r"왜.{0,36}(?:실패|오류|안 되|안되)|원인.{0,12}(?:찾|분석|추적)|"
                           r"분석해|디버깅|대조해|고도화|리팩[터토]링|최적화|debug|investigate|refactor", text)
    # Explicitly asking for both actions requires enough capacity for the harder one.
    combined = re.search(r"(?:분석|검증|설계|수정|구현|개선|테스트|검토|확인|개발|적용|반영|고도화|최적화|리팩[터토]링)"
                         r"\s*(?:하[고며]|한\s*(?:뒤|후|다음)|해서)|"
                         r"(?:요약|번역)(?:하고|한 뒤|한 후).{0,80}(?:분석|검증|구현|비교|확인)|"
                         r"\band (?:then )?(?:analyze|verify|implement|debug)\b", text)
    if edit and not combined and not (check and check.start() > edit.start()):
        return "edit"
    implement = re.search(
        r"(?:구현|개발|작성|추가|수정|교체|연동|적용|변경|개선|반영|설치|업데이트|배포|고도화)(?:을|를)?\s*"
        r"(?:진행|해|하자|하고|해서|한 뒤|한 후|부탁|좀|$)|만들어\s*줘|고쳐\s*줘|"
        r"\b(?:implement|build|update|modify|fix|deploy|add|create)\b", text)
    explain = re.search(r"뭐야|무슨 뜻|뜻이|무엇|정의|어떤 (?:기능|뜻)|차이가|설명해|what (?:is|does)", text)
    if re.search(r"(?:변경|구현|수정|개발|설치|배포)(?:은|는)?\s*(?:없이|하지\s*말고|하지마)", text) and not diagnostic:
        return "check" if check else "explain"
    if re.search(r"어떻게.{0,18}(?:구현|개발|적용|설치)(?:하나요|해야|하는|할 수)|how (?:can|do|would) i ", text) and not combined:
        return "explain"
    if explain and not (implement or combined or diagnostic or check):
        return "explain" if technical or "차이" in text or len(text)>60 else "simple"
    if technical:
        return "risk"

    if re.search(r"(?:여전히|계속|같은|또|아직도).{0,18}(?:오류|실패|안 돼|안돼|안 되|안되|에러)|"
                 r"still (?:fails|broken|doesn.t work)", text):
        return "retry"

    if not (combined or diagnostic) and re.fullmatch(
            r"(?:이 |해당 )?(?:용어|단어|약어|옵션|설정|[a-z0-9_.-]+)(?:의|이|가|은|는)?\s*"
            r"(?:뜻|의미|정의)(?:이|가|를)?\s*(?:뭐야|알려\s*줘|설명해\s*줘)?[?.!]*", text):
        return "simple"
    if (implement or diagnostic or check) and scope(text):
        return "wide_test" if implement and (diagnostic or check or re.search(r"검증|배포|설치|테스트",text)) else "wide"
    if implement and re.search(r"백업|배포|설치|업데이트|deploy|install", text) and re.search(
            r"개발|구현|고도화|수정|개선|implement|build", text):
        return "delivery"
    if check:
        if diagnostic or combined:
            return "reason"
        if verify and _RESULT.search(text) and not implement:
            return "verify_result"
        return "check"
    if diagnostic or combined:
        return "reason"
    if re.search(r"해결|수정|고쳐|반영|적용|이어서|재개", text) and re.search(
            r"아까|앞서|이전|그 문제|해당 문제|원래 작업|원래 하던", text):
        return "resume"

    # An acknowledgement alone or an elliptical instruction inherits context.
    follow = len(text) <= 80 and re.fullmatch(
        r"(?:(?:응|네|좋아|그래|그럼|그러면|그렇게|그대로|계속|이어서|그거|그걸|그 방법으로|다음 단계로)[, .]*)*"
        r"(?:(?:수정|진행|적용|반영|구현|개발|해결|시작)(?:해|하자|해줘|해 줘|해 주세요)?|"
        r"해 줘|해줘|고쳐 줘|해결 방법은|어떻게 고쳐|다음은|go ahead|continue|do it)?[.!?~ ]*", text)
    if follow:
        return "follow"
    if implement:
        return "implement"
    return "general"


def parse(prompt, home=None, path=None, session=None):
    text = request_text(prompt)
    # References such as "방금" may precede reported speech. Only strip it for
    # the action parser, so checking the result doesn't replace the original task.
    action = re.split(r"하지(?:는)? 말고|대신에? |아니라 |"
                      r"(?:달라고|달라며|해달랬|했는데|했었는데|시켰는데)|"
                      r"\binstead(?: of that)?[, ]+", text)[-1].strip()
    reset = re.search(r"다른 (?:주제|작업|질문)|(?:새|새로운) (?:주제|작업|질문)|무관하게|별개로|new topic|unrelated", text)
    reference = re.search(r"아까|앞서|방금|그 문제|이 문제|해당 문제|위에서|이전(?:에| 작업)|그 부분", text)
    intent = operation(requested_action(action))
    if intent == "implement" and (reference or re.search(r"그대로|이어서|그 방식|같은 방식|나머지",action)):
        intent = "resume"
    evidence = None
    if home and session and not reset and intent in ("follow","resume","retry"):
        evidence = recent_work(home,path,session)
    return intent, bool(reset), bool(reference), evidence


def classify(parsed, previous=None, focus=None):
    """Track both the last reply type and the underlying task across editing detours."""
    intent, reset, reference, evidence = parsed
    if reset:
        previous = focus = None
    if intent == "empty":
        return None, intent, None
    if intent == "edit":
        return EDIT, intent, focus
    if intent == "simple":
        return SIMPLE, intent, focus
    if intent == "risk":
        return DEEP, intent, DEEP
    if intent in ("wide_test","delivery"):
        return DEEP, intent, DEEP
    if intent == "wide":
        return REASON, intent, REASON
    if intent == "explain":
        return NORMAL, intent, focus
    if intent == "implement":
        return NORMAL, intent, NORMAL
    if previous is not None and evidence and previous not in (EDIT,SIMPLE):
        if evidence == "failed_runs":
            return DEEP, evidence, DEEP
        if evidence == "changed_files" and intent != "retry":
            level = DEEP if focus == DEEP else REASON
            return level, evidence, level
    if intent == "retry":
        level = DEEP if focus in (REASON, DEEP) else REASON
        return level, intent, level
    if intent == "resume" and focus is not None:
        return focus, intent, focus
    if intent == "reason":
        level = DEEP if reference and focus == DEEP else REASON
        return level, intent, level
    if intent == "verify_result":
        # A specific result check has its own cost even after a difficult task.
        return NORMAL, intent, focus if focus is not None else NORMAL
    if intent == "check":
        level = focus if reference and focus in (REASON,DEEP) and previous == focus else NORMAL
        if level != NORMAL:
            return level, "task_check", focus
        return level, intent, focus if reference and focus is not None else level
    if intent == "follow" and previous is not None:
        return previous, intent, focus
    return NORMAL, "general", NORMAL


def remember(db, session, parsed, model, generation, stamp=None):
    # Independent table leaves 0.14.0's schema readable after rollback.
    db.execute("""CREATE TABLE IF NOT EXISTS advice_context(
        session TEXT PRIMARY KEY, generation TEXT, level INTEGER, family TEXT,
        reason TEXT, focus INTEGER, stamp INTEGER)""")
    now = int(time.time()) if stamp is None else stamp
    prior = db.execute("""SELECT level,focus FROM advice_context
        WHERE session=? AND generation=? AND stamp BETWEEN ? AND ?""",
        (session, generation, now-CONTEXT_SECONDS, now)).fetchone()
    level, reason, focus = classify(parsed, *(prior or (None, None)))
    family = str(model).lower().split("-")[-1]
    if family not in ("sol", "terra", "astra", "luna"):
        family = None
    db.execute("INSERT OR REPLACE INTO advice_context VALUES(?,?,?,?,?,?,?)",
               (session, generation, level, family, reason, focus, now))
    db.execute("DELETE FROM advice_context WHERE rowid NOT IN (SELECT rowid FROM advice_context ORDER BY stamp DESC,rowid DESC LIMIT 128)")
