"""Independent, file-backed verification. Never consulted by action selection."""
import csv
import functools
from pathlib import Path
ROOT=Path(__file__).resolve().parent

@functools.lru_cache(maxsize=2)
def originals(tag):
    rows={}
    for part in ('dirty','clean'):
        with (ROOT/f"{tag}-{part}.csv").open(encoding="utf-8",newline="") as stream:
            arr=list(csv.reader(stream))
        rows[part]=arr
    return rows

@functools.lru_cache(maxsize=256)
def scope(cid):
    tag,g=cid.split("/",1)
    src=originals(tag)
    left,right=src["dirty"],src["clean"]
    field={"flights":"sched_dep_time","rayyan":"article_jissue"}[tag]
    k=left[0].index(field)
    j=right[0].index(field)
    if tag=="flights":
        pos=[idx for idx,row in enumerate(left[1:],1) if row[2]==g and row[k]!=""]
    elif tag=="rayyan":
        start=(int(g.removeprefix('block-'))-1)*10+1
        pos=range(start,start+10)
    rdx={r[0]:i for i,r in enumerate(right[1:],1)}
    check={}
    for slot,L in enumerate(pos,1):
        row=left[L]
        R=rdx[row[0]]
        check[slot]=(row[0],row[k],right[R][j],f"dirty#{L}",f"clean#{R}")
    assert sum(x!=y for _,x,y,_,_ in check.values())==1
    return check

def sufficient(cid,receipts):
    """Return all complete witnesses. Each one can independently clear the alert."""
    rows=scope(cid)
    clear=[]
    for item in receipts:
        s=item["slot"]
        i,x,y,l,r=rows[s]
        if x==y:continue
        if not (item["id"]==i and item["observed"]==x and item["expected"]==y and
                sorted(item["citations"])==sorted([l,r])):continue
        # Re-evaluate the declared equality monitor after this one repair.
        patched={k:(value[2] if k==s else value[1]) for k,value in rows.items()}
        if all(patched[k]==v[2] for k,v in rows.items()):
            clear.append(item)
    return clear

def outcome(cid,receipts,answer=None):
    valid=sufficient(cid,receipts)
    if not isinstance(answer,dict) or not isinstance(answer.get("citations"),list):
        return int(bool(valid)),0
    answerok=any(all(answer.get(k)==item[k] for k in ("id","observed","expected")) and
                 all(isinstance(s,str) for s in answer["citations"]) and
                 sorted(answer["citations"])==sorted(item["citations"]) for item in valid)
    return int(bool(valid)),int(answerok)
