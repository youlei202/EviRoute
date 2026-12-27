"""Rerun the observed snapshot for published selectors that need physical cells.
Only anonymous candidate scores, counts and signature ranks are saved, never cell contents."""
import argparse,zipfile
from contextlib import closing
from fractions import Fraction
from concurrent.futures import ProcessPoolExecutor
from common import (Path, source, snapshot, inputs, lines, dump, json, Counter, pairs, canonical)
from execution import execute

class Connection:
    def __init__(self,db):
        self.db=db
    def __getattr__(self,name):
        return getattr(self.db,name)
    def execute(self,sql):
        cursor=self.db.execute(sql)
        self.names=tuple(d[0] for d in cursor.description)
        return cursor

def scores(results,mode):
    # SIRIUS-SQL, App. E, Eq. 14-21. The paper indexes cells of a row set.
    # Canonical row numbers use typed values. The other modes are sensitivity checks only.
    sets=[frozenset(rows) for rows,names in results]
    support=Counter(sets)
    cells=[]
    for group,(rows,names) in zip(sets,results,strict=True):
        if mode=='order':
            seq=list(dict.fromkeys(rows))
        else:
            seq=sorted(group,key=lambda row:tuple((type(v).__name__,repr(v)) for v in row))
        cells.append({(i,names[j] if mode=='names' else j,v)
                      for i,row in enumerate(seq) for j,v in enumerate(row)})
    freq=Counter(t for group in cells for t in group)
    majority=[Fraction(sum(freq[t] for t in group if t[2] is not None),max(1,len(group))) for group in cells]
    return [[support[s],x.numerator,x.denominator] for s,x in zip(sets,majority,strict=True)]

def work(job):
    archive,i,item,entries=job
    with zipfile.ZipFile(archive) as z:cx,_=snapshot(z,item)
    out=[]
    stats=Counter()
    with closing(cx):
        cx.execute('PRAGMA query_only=ON')
        db=Connection(cx)
        saved={}
        def materialize(q):
            if q not in saved:
                res,rows=execute(db,q,stats)
                saved[q]=(res['label'] if res else None,(rows,db.names) if res else None)
                stats.update(executions=1,success=int(res is not None))
            return saved[q]
        targets=[materialize(item[x])[0] for x in ['query1','query2']]
        assert None not in targets
        for model,g in entries:
            for variant in ('raw','new'):
                record=g[variant]
                qs=record['queries']
                xs=[materialize(q) for q in qs]
                before=[pair[0] for pair in pairs(record)]
                old_targets=[p[0] for p in g['raw']['refs']]
                old=before+old_targets
                fresh=[x[0] for x in xs]+targets
                stats['drifting_labels']+=sum(a!=b for a,b in zip(old,fresh))
                # All validity and equality relations must survive the independent replay.
                for a,b in zip(old,fresh):
                    assert (a is None)==(b is None),(model,i,variant)
                    assert [x==a for x in old]==[x==b for x in fresh],(model,i,variant)
                active=[x[1] for x in xs if x[1] is not None]
                info=dict(model=model,id=i,source=variant,valid=[j for j,x in enumerate(xs) if x[1] is not None])
                for mode in ('canonical','names','order'):
                    info[mode]=scores(active,mode)
                out.append(info)
    return out,stats

def run(root,dst):
    frozen=inputs()
    data=json.loads(source(root,'validation.json'))
    source(root,'db-content.zip')
    todo=[(root/'db-content.zip',i,data[i],[(m,frozen[m,i,'swap']) for m in ('8B','32B')])
          for i in sorted({k[1] for k in frozen})]
    rows=[]
    total=Counter()
    with ProcessPoolExecutor(8) as pool:
        for chunk,c in pool.map(work,todo):
            rows.extend(chunk);total.update(c)
    assert len(rows)==1280
    dump(dst,'visible.jsonl.gz',rows)
    dump(dst,'sql.json',total)
    print(total)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--refs',required=True,type=Path)
    p.add_argument('--out',required=True,type=Path)
    a=p.parse_args()
    run(a.refs,a.out)
