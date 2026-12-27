"""Independent runner utilities for BIRD. No gold path is read here."""
from pathlib import Path
import base64,collections,hashlib,gzip,json,os,sqlite3,sys,time
from fetch import HERE,sha
S=HERE.parent
sys.path[:0]=[str(S/x) for x in ('repair_e11','repair_e11b_eval','repair_e11b_algo','repair_literature','repair_revision','repair_evaluation','repair_audit')]
from engine import Meter,order_hash
from execution import execute
from common import dump,lines,check
import probe
LOCK=json.loads((HERE/'workload.json').read_text())
SOURCES=json.loads((HERE/'sources.json').read_text())
PANEL=os.environ.get('E11B_PANEL','bird')
if PANEL!='bird':
    assert PANEL in ('same185','extra87')
    LOCK=json.loads((HERE/(PANEL+'.json')).read_text())
    SOURCES=LOCK
MODELS=['8B','32B']
ARMS=['raw','old','new','masked']
def visible(schema):
    # The public BIRD schema is canonical. No abbreviated or surrogate columns.
    return {t.strip().casefold():{c.strip().casefold() for c in cols.split(',')}
            for t,cols in (piece.split(':',1) for piece in schema.split('|'))}
probe.visible=visible
def read(work,k):
    src=work/'inputs'/(k+'.jsonl')
    assert sha(src)==LOCK[k]
    items=list(lines(src))
    assert len(items)==LOCK['n'] and all(i==r['id'] for i,r in enumerate(items))
    return items
def open_db(work,name):
    src=work/'inputs'/'databases'/name/(name+'.sqlite')
    assert src.stat().st_size==SOURCES['images'][name]['size']
    db=sqlite3.connect(src.resolve().as_uri()+'?mode=ro&immutable=1',uri=True,cached_statements=0)
    db.execute('pragma trusted_schema=OFF')
    db.execute('pragma query_only=ON')
    db.execute('pragma temp_store=MEMORY')
    db.execute('pragma cache_size=-32768')
    db.execute('select name from sqlite_schema').fetchall()
    return db

def preflight(work):
    check(HERE/'input.sha256')
    assert os.getenv('PYTHONHASHSEED')=='0'
    for k,v in SOURCES['images'].items():
        assert sha(work/'inputs'/'databases'/k/(k+'.sqlite'))==v['db_sha']

def actually_run(cx,sql,allowed=None):
    meter=Meter(cx)
    tally=collections.Counter()
    result,data=execute(meter,sql,tally,readable=allowed)
    info=dict(label=None if result is None else result['label'],failure=next(iter(tally),None),
              rows=meter.fetched,ticks=meter.ticks,cols=len(meter.names) if result else 0)
    return info,None if result is None else (data,meter.names)

def store(path,x):
    def fallback(obj):
        assert isinstance(obj,bytes)
        return {'binary':base64.b64encode(obj).decode('ascii')}
    temp=path.with_suffix('.partial')
    with gzip.open(temp,'wt',compresslevel=2) as fp:
        json.dump(x,fp,default=fallback,separators=(',',':'),ensure_ascii=False)
    temp.replace(path)
def restore(path):
    def decode(obj):
        if set(obj)=={'binary'}:return base64.b64decode(obj['binary'])
        return obj
    with gzip.open(path,'rt') as fp:return json.load(fp,object_hook=decode)
def cellpath(work,mode,i):
    return work/'cells'/mode/(str(i)+'.json.gz')
def groups(rows,n):
    by=collections.defaultdict(list)
    for r in rows:by[r['db']].append(r)
    keys=sorted(by,key=lambda k:-SOURCES['images'][k]['size'])
    return [(k,by[k][a:a+n]) for a in range(0,max(map(len,by.values())),n) for k in keys if a<len(by[k])]
def generation(folder,m):
    src=folder/m
    out={}
    script=S/'quality_b200'/('generate.py' if m=='8B' else 'generate32.py')
    for shard in [0,1]:
        meta=json.loads((src/f'meta-{shard}.json').read_text())
        assert meta['shard']==shard and meta['prompts_sha']==LOCK['prompts']
        assert meta['code_sha']==sha(script) and meta['model']=='Qwen/Qwen3-'+m
        assert meta['batch']==12 and not meta['thinking'] and meta['limit']==4096
        for g in lines(src/f'output-{shard}.jsonl'):
            i=g['id']
            assert i%2==shard and i not in out
            assert len(g['queries'])<=4 and (g['status']=='ok')==bool(g['queries'])
            out[i]=g
    assert sorted(out)==list(range(LOCK['n']))
    return out
