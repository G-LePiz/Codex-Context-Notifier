"""Bounded, opt-in tray reconciliation. No Python hook commands are run."""
from contextlib import closing
import hashlib
import runpy
import sqlite3
import threading
import time

LABELS = {"active":"진행 중", "saved":"저장 완료", "logged":"저장 확인",
          "disabled":"추천 꺼짐", "pending":"입력 대기", "unverified":"요청 확인 대기",
          "deferred":"저장 보류", "account":"계정 미확인", "anchor":"입력 기준 없음",
          "path":"경로 미확인", "missing":"기록 없음", "changed":"입력 변경"}


def history(data, sid):
    key = hashlib.sha256(sid.encode()).hexdigest()
    try:
        with closing(sqlite3.connect((data/"health.sqlite3").resolve().as_uri()+"?mode=ro",
                                     uri=True,timeout=.04)) as db:
            events = db.execute("""SELECT hook,status,strftime('%m-%d %H:%M:%S',stamp,'localtime')
                FROM hook_trace WHERE session=? ORDER BY rowid DESC LIMIT 5""",(key,)).fetchall()
        names = {"UserPromptSubmit":"입력","PreToolUse":"도구","Stop":"종료",
                 "PreCompact":"압축 전","PostCompact":"압축 후"}
        return " · ".join(f"{names[name]} {stamp} {'성공' if status=='성공' else '오류'}"
                          for name,status,stamp in events if name in names and stamp)
    except (OSError,sqlite3.Error):
        return ""


def recent(policy, home):
    state = policy["latest_store"](home,"state")
    if not state:
        return []
    with closing(policy["readonly"](state)) as db:
        cols = {r[1] for r in db.execute("PRAGMA table_info(threads)")}
        if "updated_at" not in cols:
            return []
        # sync() independently checks the owner, archive status and transcript.
        return [r[0] for r in db.execute("""SELECT id FROM threads WHERE archived=0
            AND updated_at>=? ORDER BY updated_at DESC LIMIT 3""",(int(time.time())-21600,))]


class Worker:
    def __init__(self, home, helper):
        self.home, self.helper = home, helper
        self.data = home/"plugins/data/context-notifier-context-notifier-local"
        self.thread = self.module = None
        self.last = (None,"")
        self.due = 0

    def poll(self, sample, automatic):
        sid = sample.get("sid")
        if not sid:
            return
        previous, detail = self.last
        if previous == sid:
            sample["syncHealth"] = detail
        if self.thread and self.thread.is_alive():
            return
        now = time.monotonic()
        if previous == sid and now < self.due:
            return
        visible = bool(automatic and sample.get("windowMatched") and sample.get("headerMatched"))
        self.due = now+2
        self.thread = threading.Thread(target=self.run,args=(sid,visible),daemon=False)
        try:
            self.thread.start()
        except RuntimeError:
            self.last = sid,"동기화 시작 지연"

    def run(self, sid, visible):
        try:
            if self.module is None:
                self.module = runpy.run_path(str(self.helper))
            sync = self.module["sync"]
            result = sync(self.home,self.data,sid,visible)
            label = LABELS.get(result["reason"],"조회 오류")
            if result["reason"] == "unchanged":
                label = "변경 없음"
            events = history(self.data,sid)
            self.last = sid, "선택 대화 동기화  "+label+"\n최근 훅  "+(events or "기록 없음")
            for other in recent(self.module["policy"],self.home):
                if other != sid:
                    sync(self.home,self.data,other,False)
        except Exception:
            self.last = sid,"동기화 조회 지연"
