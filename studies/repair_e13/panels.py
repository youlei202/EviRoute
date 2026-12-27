"""Reproduce the two workload draws. No model outputs or filtering by outcomes."""
from collections import Counter
from contextlib import closing
from pathlib import Path
import hashlib, json, shutil, sqlite3, sys, zipfile
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'repair_e11b'))
from prepare_bird import HEADER

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()

def checksum(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def packet(p,x):
    val=(json.dumps(x,ensure_ascii=False,indent=2,sort_keys=True)+'\n').encode()
    if p.exists():assert p.read_bytes()==val,p
    else:p.write_bytes(val)

def lines(p,rows):
    p.write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in rows))
    return checksum(p)

def draw(work,panel):
    if panel=='spider':
        assert checksum(work/'spider.zip')=='00636695dabed6b5f4b8328a16b13e069a2f16591d5efcce57660669c85b121b'
        with zipfile.ZipFile(work/'spider.zip') as archive:
            items=json.loads(archive.read('spider_data/test.json'))
        assert len(items)==2147
        return list(enumerate(items)),{}
    assert panel=='bird'
    assert checksum(work/'train.jsonl')=='2ee64aa593e1adc59be7d5b9ce2395372a8ee27fdd94a3fb4d2fe09f3cd34bc8'
    items=list(map(json.loads,(work/'train.jsonl').open()))
    dbs=Counter(x['db_id'] for x in items)
    assert (len(items),len(dbs))==(6601,69)
    reserved={d:dbs[d] for d in sorted(dbs,key=lambda x:digest('E12-v1|db|'+x))[:14]}
    eligible=[i for i,x in enumerate(items) if x['db_id'] not in reserved]
    ids=sorted(eligible,key=lambda i:digest('E12-v1|id|'+str(i)))[:2048]
    assert len(set(ids))==2048
    return [(i,items[i]) for i in sorted(ids)],reserved

def dbpath(work,panel,name):
    assert Path(name).name==name and name not in ('.','..')
    return work/panel/'db'/(name+'.sqlite')

def snapshot(path):
    cx=sqlite3.connect(path.resolve().as_uri()+'?mode=ro&immutable=1',uri=True,cached_statements=0)
    for x in ['trusted_schema=OFF','query_only=ON','temp_store=MEMORY','cache_size=-32768']:
        cx.execute('PRAGMA '+x)
    cx.execute('SELECT name FROM sqlite_schema').fetchall()
    return cx

def expand(work,panel,archive,dbs):
    for d in sorted(dbs):
        out=dbpath(work,panel,d)
        if panel=='spider':
            key='spider_data/test_database/'+d+'/'+d+'.sqlite'
        else:
            keys=[k for k in archive.namelist() if k.endswith('/'+d+'/'+d+'.sqlite') or k==d+'/'+d+'.sqlite']
            assert len(keys)==1,(d,keys)
            key=keys[0]
        if out.exists() and out.stat().st_size==archive.getinfo(key).file_size:continue
        with archive.open(key) as src,out.with_suffix('.partial').open('wb') as dst:
            shutil.copyfileobj(src,dst,4*1024**2)
        out.with_suffix('.partial').replace(out)

def prepare(work,panel):
    dest=work/panel
    dest.mkdir(exist_ok=True)
    (dest/'db').mkdir(exist_ok=True)
    (HERE/panel).mkdir(exist_ok=True)
    take,reserved=draw(work,panel)
    dbs=Counter(x['db_id'] for _,x in take)
    if panel=='spider':
        with zipfile.ZipFile(work/'spider.zip') as archive:expand(work,panel,archive,dbs)
    else:
        with zipfile.ZipFile(work/'train_databases.zip') as archive:expand(work,panel,archive,dbs)
    schema={};meta={};ambig=[]
    for d in sorted(dbs):
        path=dbpath(work,panel,d)
        with closing(snapshot(path)) as cx:
            tables=[t for t, in cx.execute("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            cols={t:[r[0] for r in cx.execute("SELECT name FROM pragma_table_info(?)",(t,))] for t in tables}
        if any(set(s)&set(',:|') for t,cs in cols.items() for s in [t,*cs]):ambig.append(d)
        schema[d]='  | '.join(t+' : '+' , '.join(cs) for t,cs in cols.items())
        meta[d]=dict(n=dbs[d],size=path.stat().st_size,db_sha=checksum(path),schema_sha=digest(schema[d]))
    public=[];ref=[];first=[]
    for i,(orig,x) in enumerate(take):
        name=x['db_id']
        text=x['question']+('\nContext: '+x['evidence'] if x.get('evidence') else '')
        raw=schema[name]
        public.append(dict(id=i,db=name,schema=raw,question=text))
        first.append(dict(id=i,prompt=HEADER+raw+'\nRequest:\n'+text))
        ref.append(dict(id=i,db=name,query=x['query'] if panel=='spider' else x['SQL']))
    info=dict(n=len(take),databases=meta,reserved=reserved,source_ids=[j for j,x in take],
              delimiters=ambig,with_evidence=sum(bool(x.get('evidence')) for j,x in take))
    for k,data in [('draft',first),('public',public),('gold',ref)]:
        info[k]=lines(dest/(k+'.jsonl'),data)
    packet(HERE/panel/'manifest.json',info)
    print(panel,len(take),len(dbs),'dbs','delimiter issues',ambig,'max chars',max(len(r['prompt']) for r in first))
if __name__=='__main__':prepare(Path(sys.argv[1]),sys.argv[2])
