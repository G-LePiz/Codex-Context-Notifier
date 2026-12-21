"""Local portable settings and a single project's training data. No transcript export."""
from contextlib import closing
import json
import sqlite3

# Never inherit machine-specific permissions, automatic installation, or archive policy.
KEYS = ("percent","warning","completion","widget","widgetTitle","widgetMode",
        "widgetTheme","widgetOpacity","motion","suggest","bias","minModel","maxModel",
        "minEffort","maxEffort","quiet","quietStart","quietEnd","eco")
TABLES = {"rules":("personal_rules","task,value"),"exclude":("personal_excluded","task"),
          "votes":("personal_votes","task,vote"),"usage":("personal_use","task,model,effort,matched")}


def encode(kind, values):
    return json.dumps({"format":"notifier-1","kind":kind,"values":values},ensure_ascii=False,indent=2)


def decode(kind, text):
    if not isinstance(text,str) or len(text)>262144:
        raise ValueError("size")
    obj = json.loads(text)
    if not isinstance(obj,dict) or set(obj)!={"format","kind","values"} or obj["format"]!="notifier-1" or obj["kind"]!=kind:
        raise ValueError("format")
    if not isinstance(obj["values"],dict):
        raise ValueError("values")
    return obj["values"]


def validate(tables, personal):
    if set(tables)!=set(TABLES):
        raise ValueError("table")
    for key,(_,columns) in TABLES.items():
        groups = {}
        if not isinstance(tables[key],list):
            raise ValueError("rows")
        for row in tables[key]:
            if not isinstance(row,list) or len(row)!=len(columns.split(",")):
                raise ValueError("row")
            task = row[0]
            if task not in (*personal["TASKS"],"일반") and not (key=="rules" and task==""):
                raise ValueError("task")
            groups[task]=groups.get(task,0)+1
            if groups[task] > {"usage":20,"votes":5}.get(key,1):
                raise ValueError("limit")
            if key=="usage" and (row[1] not in personal["MODELS"] or row[2] not in (*personal["EFFORTS"],"None","Minimal","XHigh","Max")):
                raise ValueError("usage")
            allowed = (0,1) if key=="usage" else (-1,0,1,2) if key=="rules" and task else (-1,0,1)
            if key!="exclude" and (type(row[-1]) is not int or row[-1] not in allowed):
                raise ValueError("value")
    if not any(tables.values()):
        raise ValueError("empty")


def read_project(db, project):
    present={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return {key:([list(r) for r in db.execute(
        f"SELECT {columns} FROM {table} WHERE project=? ORDER BY rowid",(project,))]
        if table in present else []) for key,(table,columns) in TABLES.items()}


def restore(data, personal, project, rows):
    validate(rows,personal)
    data.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(data/"notifications.sqlite3",timeout=1)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        personal["schema"](db)
        old = read_project(db, project)
        if any(old.values()):
            # Never silently overwrite an existing profile. Leave a local undo file.
            from datetime import datetime
            name = "before-import-"+datetime.now().strftime("%Y%m%d-%H%M%S-%f")+".json"
            with (data/name).open("x",encoding="utf8") as f:
                f.write(encode("project",old))
        db.execute("DELETE FROM personal_current WHERE project=?", (project,))
        for key,(table,columns) in TABLES.items():
            db.execute(f"DELETE FROM {table} WHERE project=?",(project,))
            token = key in ("usage","votes")
            fields = ("token," if token else "")+"project,"+columns
            values = ("hex(randomblob(16))," if token else "")+",".join("?" for _ in range(2+columns.count(",")))
            db.executemany(f"INSERT INTO {table}({fields}) VALUES({values})",[(project,*r) for r in rows[key]])
        return {"saved":True,"transferNote":"프로젝트 학습 자료를 가져왔습니다. 다음 요청부터 반영됩니다."+
                (" 이전 자료는 플러그인 데이터 폴더에 "+name+"로 백업했습니다." if any(old.values()) else "")}


def transfer(core,home,data,payload,manager):
    kind = payload["kind"]
    body = payload.get("body")
    if kind=="settings":
        options=manager["load"](data)
        if body is None:
            return {"portableJson":encode(kind,{k:options[k] for k in KEYS})}
        values=decode(kind,body)
        if set(values)!=set(KEYS):
            raise ValueError("settings")
        options.update(values)
        manager["validate_options"](options)
        return {"options":options}
    if kind!="project" or not payload.get("sid"):
        raise ValueError("project")
    sid=payload["sid"]
    sample=core["request"](home,"snapshot",[sid]).get("current") or {}
    project=sample.get("projectKey")
    if not project or sample.get("sid")!=sid or sample.get("projectName")!=payload.get("project"):
        return {"error":"프로젝트를 확인할 수 없습니다. 설정을 다시 열어 주세요."}
    if body is not None:
        return restore(data,core["personal"],project,decode(kind,body))
    with closing(core["archive"]["readonly"](data/"notifications.sqlite3")) as db:
        rows=read_project(db,project)
    if not any(rows.values()):
        return {"error":"이 프로젝트에 내보낼 학습 자료가 없습니다."}
    validate(rows,core["personal"])
    return {"portableJson":encode(kind,rows)}
