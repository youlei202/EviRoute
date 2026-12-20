"""Independent, post hoc existence check for a precommitted SQL plan.

Run with Python 3.12 / SQLite 3.46.1: python supervisor-extrema.py
Optionally pass a directory with pinned raw CSVs and cases.jsonl. Missing CSVs
are read from the pinned public source, never sent or persisted by this script.
"""
from pathlib import Path
import csv, io, json, sqlite3, sys
from collections import Counter, defaultdict
from hashlib import sha256
from urllib.request import urlopen

REV="7be1334b8c7bbdac3f47ef514fb3e1e8c5fc181c"
BASE=f"https://raw.githubusercontent.com/BigDaMa/raha/{REV}/datasets"
FOLDER=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).parent/"research"
HASHES={
  "flights-clean.csv":"0acfcfd8985b06fdd363965c9e8d9522c43e7589a93d79ae7dc311e1c37fdf3b",
  "flights-dirty.csv":"1b5c1afa10aa0e7c20fd7e14d05c56772715b2771aa0f5fa67ed1709e1eecd46",
  "rayyan-clean.csv":"23159f43c0706782388ed8957ad0c74eb7b88bc98f34d65bd49296e186d4673f",
  "rayyan-dirty.csv":"7e25e6db262b0c72ca2d9735d5959599cf5a582e1c705459507c7b45d0d1d174"}
# Two separate statements, decided simultaneously at entry. Neither consumes
# the result of the other. The same SQL is used on both datasets without filters.
BASE_SELECT="SELECT d.slot,d.id,d.val,r.val,d.source_row,r.source_row FROM d JOIN r ON d.id=r.id"
PLAN=tuple(BASE_SELECT+" ORDER BY d.val "+order+" LIMIT 1" for order in ["ASC","DESC"])

def input_rows(tag,kind):
    fn=f"{tag}-{kind}.csv"
    fp=FOLDER/fn
    data=fp.read_bytes() if fp.is_file() else urlopen(f"{BASE}/{tag}/{kind}.csv",timeout=30).read()
    assert sha256(data).hexdigest()==HASHES[fn]
    reader=csv.reader(io.StringIO(data.decode("utf-8"),newline=""))
    header=next(reader)
    return [dict(zip(header,r,strict=True)) for r in reader]

def groups(tag):
    a,b=input_rows(tag,'dirty'),input_rows(tag,'clean')
    key,field=('tuple_id','sched_dep_time') if tag=='flights' else ('id','article_jissue')
    ref={r[key]:(i,r) for i,r in enumerate(b,1)}
    assert len(set(r[key] for r in a))==len(a)==len(b)==len(ref)
    ret=defaultdict(list)
    for i,r in enumerate(a,1):
        j,s=ref[r[key]]
        assert i==j
        if tag=='flights':
            if not r[field]: continue
            g=r['flight']
        else: g=f"block-{(i-1)//10+1:03d}"
        ret[f"{tag}/{g}"].append((r[key],r[field],s[field],i,r.get("src")))
    return ret

def db_for(rows,index):
    db=sqlite3.connect(":memory:",cached_statements=0)
    db.executescript("""
      CREATE TABLE d(slot INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, val TEXT NOT NULL, source_row INTEGER, provider TEXT);
      CREATE TABLE r(id TEXT PRIMARY KEY, val TEXT NOT NULL, source_row INTEGER) WITHOUT ROWID;
    """)
    if index: db.execute("CREATE INDEX idx_val ON d(val)")
    db.executemany("INSERT INTO d VALUES(?,?,?,?,?)",[(idx,c,x,i,z) for idx,(c,x,y,i,z) in enumerate(rows,1)])
    db.executemany("INSERT INTO r VALUES(?,?,?)",[(c,y,i) for c,x,y,i,z in rows])
    db.commit()
    db.execute("PRAGMA query_only=ON")
    return db

def charge(db,sql,params=(),remaining=None):
    n=0
    def meter():
        nonlocal n
        n+=1
        # The two fixed statements have spare budget in every selected case.
        return remaining is not None and n>=remaining
    db.set_progress_handler(meter,1)
    try: result=db.execute(sql,params).fetchall()
    finally: db.set_progress_handler(None,0)
    return result,n

def run(tag,archive):
    allgroups=groups(tag)
    diff=lambda rows:{c for c,x,y,i,z in rows if x!=y}
    hist=Counter(len(diff(v)) for v in allgroups.values())
    sel=[k for k,v in allgroups.items() if len(diff(v))==1]
    sel.sort(key=lambda k:sha256(k.encode()).hexdigest())
    budget,without= [],[]
    totals=Counter()
    for pos,k in enumerate(sel):
        rows=allgroups[k]
        db=db_for(rows,True)
        receipts=[]
        costs=[]
        p,pc=charge(db,"SELECT slot,val FROM d ORDER BY slot")
        truth=diff(rows)
        for j,(c,x,y,i,z) in enumerate(rows,1):
            q,vc=charge(db,BASE_SELECT+" WHERE d.slot=?",(j,))
            assert q==[(j,c,x,y,i,i)] and p[j-1]==(j,x)
            if archive:
                a=archive[k]
                assert a["locations"][j-1]==({"slot":j,"provider":z} if z else {"slot":j})
                assert a["preview"][j-1]=={"slot":j,"observed":x}
                assert a["verify"][j-1]==dict(slot=j,id=c,observed=x,expected=y,citations=[f"dirty#{i}",f"clean#{i}"])
                assert (a["preview_cost"],a["verify_cost"],a["budget"])==(pc,vc,pc+vc)
            costs.append(vc)
        assert len(set(costs))==1
        budget.append(pc+vc)
        left=pc+vc
        for sql in PLAN:
            out,paid=charge(db,sql,remaining=left)
            assert len(out)==1
            left-=paid
            receipts.extend(out)
            totals[f"sql_cost_{paid}"]+=1
        assert left>=0
        # Check both receipt locations and values, then replay on an isolated copy.
        corrected={c:x for c,x,y,i,z in rows}
        matched=set()
        for j,c,x,y,rd,rr in receipts:
            assert rows[j-1][:4]==(c,x,y,rd) and rd==rr
            if x!=y:
                matched.add(c)
                corrected[c]=y
        assert matched==truth and all(corrected[c]==y for c,x,y,i,z in rows)
        totals['complete']+=1
        totals['comparison_complete']+=int(pos>=len(sel)//3)
        db.close()
        db=db_for(rows,False)
        without.append(sum(charge(db,sql)[1] for sql in PLAN))
        db.close()
    return dict(group_count=len(allgroups),mismatch_count_histogram=dict(sorted(hist.items())),
                single_mismatch_cases=len(sel),cases_evaluated_outside_development=len(sel)-len(sel)//3,
                budget_range=[min(budget),max(budget)],index_present=totals,
                without_index_uncapped_total_range=[min(without),max(without)],
                without_index_in_budget=sum(x<=b for x,b in zip(without,budget)))

a=FOLDER/"cases.jsonl"
archive={}
if a.is_file():
    assert sha256(a.read_bytes()).hexdigest()=="5256a0e1def115d8c061fd0c48c4e306b5f400199f70c08149edbb43bc57a6df"
    archive={r['case_id']:r for r in map(json.loads,a.read_text(encoding="utf-8").splitlines())}
    assert len(archive)==70
out=dict(sqlite=sqlite3.sqlite_version,commit=REV,cases_cross_checked=len(archive),plan=PLAN,
         flights=run("flights",archive), rayyan=run("rayyan",archive))
print(json.dumps(out,indent=2))
