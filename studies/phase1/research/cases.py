"""Replay projected vs audited lookup, using public raw data only. Standard library."""
import collections
import csv
import hashlib
import json
from pathlib import Path
import sqlite3
import urllib.request

ROOT=Path(__file__).resolve().parent
REV="7be1334b8c7bbdac3f47ef514fb3e1e8c5fc181c"
URL="https://raw.githubusercontent.com/BigDaMa/raha/"+REV+"/datasets/"
FILES={
    "flights-clean.csv":"0acfcfd8985b06fdd363965c9e8d9522c43e7589a93d79ae7dc311e1c37fdf3b",
    "flights-dirty.csv":"1b5c1afa10aa0e7c20fd7e14d05c56772715b2771aa0f5fa67ed1709e1eecd46",
    "rayyan-clean.csv":"23159f43c0706782388ed8957ad0c74eb7b88bc98f34d65bd49296e186d4673f",
    "rayyan-dirty.csv":"7e25e6db262b0c72ca2d9735d5959599cf5a582e1c705459507c7b45d0d1d174"}
PREVIEW="SELECT slot,val FROM d ORDER BY slot"
AUDIT="SELECT d.slot,d.id,d.val,r.val,d.source_row,r.source_row FROM d JOIN r ON d.id=r.id"
VERIFY=AUDIT+" WHERE d.slot=?"
FIELDS={"flights":"sched_dep_time","rayyan":"article_jissue"}

def raw(tag):
    out=[]
    for part in ["dirty","clean"]:
        name=tag+"-"+part+".csv"
        p=ROOT/name
        if not p.exists():
            blob=urllib.request.urlopen(URL+tag+"/"+part+".csv",timeout=30).read()
            assert hashlib.sha256(blob).hexdigest()==FILES[name]
            p.write_bytes(blob)
        assert hashlib.sha256(p.read_bytes()).hexdigest()==FILES[name]
        with p.open(encoding="utf-8",newline="") as stream:
            out.append(list(csv.DictReader(stream)))
    a,b=out
    idkey="tuple_id" if tag=="flights" else "id"
    assert len(a)==len(b)==len(set(row[idkey] for row in a))
    assert all(x[idkey]==y[idkey] for x,y in zip(a,b))
    return idkey,a,b

def batches(tag):
    idkey,a,b=raw(tag)
    field=FIELDS[tag]
    grouped=collections.defaultdict(list)
    for pos,(x,y) in enumerate(zip(a,b),1):
        if tag=="flights":
            assert (x['src'],x['flight'])==(y['src'],y['flight'])
            if x[field]=="":continue
            key=x["flight"]
        else:
            key=f"block-{(pos-1)//10+1:03d}"
        grouped[key].append((len(grouped[key])+1,x[idkey],x[field],y[field],pos,x.get('src')))
    return grouped

def database(rows):
    db=sqlite3.connect(":memory:",cached_statements=0)
    db.executescript("""
    CREATE TABLE d(slot INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, val TEXT NOT NULL, source_row INTEGER, provider TEXT);
    CREATE TABLE r(id TEXT PRIMARY KEY, val TEXT NOT NULL, source_row INTEGER) WITHOUT ROWID;
    CREATE INDEX idx_val ON d(val);
    """)
    db.executemany("INSERT INTO d VALUES(?,?,?,?,?)",[(s,i,x,u,t) for s,i,x,y,u,t in rows])
    db.executemany("INSERT INTO r VALUES(?,?,?)",[(i,y,u) for _,i,_,y,u,_ in rows])
    db.commit()
    db.execute("PRAGMA query_only=ON")
    return db

def execute(db,sql,params=(),cap=None):
    """Charge each SQLite progress callback with the interval set to one.
    Abort at the boundary, conservatively forfeiting results on interrupt.
    Metered fixed-price calls are preauthorized separately when they fit exactly.
    """
    used=0
    def meter():
        nonlocal used
        used+=1
        return cap is not None and used>=cap
    db.set_progress_handler(meter,1)
    try:
        result=db.execute(sql,params).fetchall()
    except sqlite3.OperationalError as ex:
        if str(ex)!="interrupted": raise
        return None,used
    finally:
        db.set_progress_handler(None,0)
    return result,used

def receipt(row):
    s,i,x,y,rd,rr=row
    return dict(slot=s,id=i,observed=x,expected=y,citations=[f"dirty#{rd}",f"clean#{rr}"])

def make_case(tag,key,rows):
    db=database(rows)
    preview,pc=execute(db,PREVIEW)
    q=[]
    for slot,*_ in rows:
        rec,vc=execute(db,VERIFY,(slot,))
        assert len(rec)==1
        q.append((receipt(rec[0]),vc))
    assert len({c for _,c in q})==1
    assert len(q)==len(preview)
    notices=[{"slot":s,"provider":t} if t else {"slot":s} for s,i,x,y,u,t in rows]
    return dict(case_id=tag+"/"+key,dataset=tag,field=FIELDS[tag],locations=notices,
                budget=pc+vc,preview_cost=pc,verify_cost=vc,
                preview=[{"slot":s,"observed":x} for s,x in preview],
                verify=[z for z,_ in q])

def cases():
    for tag in FIELDS:
        for key,rows in batches(tag).items():
            if sum(x!=y for s,i,x,y,u,t in rows)==1:
                yield make_case(tag,key,rows)

if __name__=="__main__":
    sample=list(cases())
    assert len(sample)==70
    blob=("".join(json.dumps(c,ensure_ascii=False)+"\n" for c in sample)).encode()
    (ROOT/"cases.jsonl").write_bytes(blob)
    print(sqlite3.sqlite_version,hashlib.sha256(blob).hexdigest())
    print(collections.Counter((c["dataset"],len(c["locations"]),c["preview_cost"],c["verify_cost"]) for c in sample))
    print(sample[-1])
