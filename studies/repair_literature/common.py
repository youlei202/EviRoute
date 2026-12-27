"""Fixed inputs for the literature comparison. Keep generation order, including duplicates."""
from pathlib import Path
import csv, gzip, hashlib, json, statistics, random, sys
from collections import defaultdict, Counter
from itertools import product
from functools import lru_cache

HERE=Path(__file__).resolve().parent
S=HERE.parent
DEST=HERE/'results'
sys.path.insert(0,str(S/'repair_audit'))
from fixtures import sha, lines, source, snapshot, canonical
from controls import GRID

def check(manifest):
    for line in manifest.read_text().splitlines():
        h,f=line.split(maxsplit=1)
        assert sha((S.parent/f).read_bytes())==h,f

def dump(dst,filename,items):
    dst.mkdir(exist_ok=True,parents=True)
    file=dst/filename
    if filename.endswith('gz'):
        with gzip.GzipFile(str(file),'wb',mtime=0) as f:
            for x in items:f.write((json.dumps(x,ensure_ascii=False,separators=(',',':'))+'\n').encode())
    elif filename.endswith('csv'):
        with file.open('w') as f:
            writer=csv.DictWriter(f,fieldnames=items[0],lineterminator='\n')
            writer.writeheader()
            writer.writerows(items)
    else:
        file.write_text(json.dumps(items,ensure_ascii=False,sort_keys=True,indent=2)+'\n')

def inputs():
    check(S/'repair.sha256')
    check(S/'repair_revision/release.sha256')
    check(HERE/'plan.sha256')
    result={}
    for m in ['8B','32B']:
        for batch,folder in [('A',S/'repair_evaluation'/('test'+m[:-1])),('B',S/'repair_main'/('rep'+m))]:
            for row in lines(folder/'receipts.jsonl.gz'):
                if row['kind']!='raw':continue
                k=m,row['id'],row['repair']
                assert k not in result and row['model']==m and len(row['queries'])<=4
                result[k]=dict(batch=batch,raw=row)
    for r in lines(S/'repair_revision/results/receipts.jsonl.gz'):
        if r['kind']=='new':
            entry=result[r['model'],r['id'],r['repair']]
            entry['new']=r
            assert len(r['queries'])<=2 and r['extra']==int(bool(r['probe']))
    for r in lines(S/'repair_revision/results/trace.jsonl.gz'):
        if r['reply']=='signature' and r['arm']=='new':
            result[r['model'],r['id'],r['operation']]['scores']=r['values']
    assert len(result)==2560 and all(set(x)=={'batch','raw','new','scores'} for x in result.values())
    return result

def pairs(row):
    return [tuple(x['label'] if x else None for x in p) for p in row['table']]

def pct(n,d=1):
    return round(100*n/d,6) if d else None

@lru_cache(maxsize=32)
def repeats(n):
    rng=random.Random(20261227)
    return [rng.choices(range(n),k=n) for _ in range(4000)]

def compare(data):
    """Database-block paired differences in percentage points."""
    names=sorted(data)
    ds=[sum(data[k]) for k in names]
    size=[len(data[k]) for k in names]
    def delta(ix):
        return 100*sum(ds[j] for j in ix)/sum(size[j] for j in ix)
    boot=[delta(ix) for ix in repeats(len(names))]
    q=statistics.quantiles(boot,n=40,method='inclusive')
    return dict(n=sum(size),dbs=len(names),pp=round(delta(range(len(names))),6),
                lo=round(q[0],6),hi=round(q[-1],6),won=sum(x>1e-10 for x in ds),lost=sum(x< -1e-10 for x in ds))
