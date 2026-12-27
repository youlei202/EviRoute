"""Execute only not-yet-seen SQL on the matching snapshot. Never read a reference."""
import sys, time
from pathlib import Path
from receipts import base, mappings, generation, keys
from receipts import ROOT,OLD
sys.path.insert(0,str(OLD))
from runtime import read,checksum,digest,freeze,dbpath,snapshot,closing,ProcessPoolExecutor
from runtime import observe,b,preserve

def job(arg):
    work,panel,db,group=arg
    out=[]
    with closing(snapshot(dbpath(work,panel,db))) as cx:
        for item,r,x,selected in group:
            assert item['db']==r['db']==x['db']==db and item['id']==r['id']==x['id']
            allowed=b.visible(item['schema'])
            extra={}
            for pred in selected.values():
                s=pred['sql']
                if s and s not in r['observed'] and s not in extra:extra[s]=observe(cx,allowed,s)[0]
            guards={}
            c=r['main']
            pre=[dict(sql=q,**r['observed'][q]) for q in c['prefix']]
            def protect(s):return preserve.protect(item['question'],pre,r['tags'],r['seq'],s)
            assert protect(None)==c['early']
            assert protect(c['steps']['profile']['sql'])==c['steps']['profile']['guard']
            for key in x['main']['ids'].values():
                if key!='frozen':guards[key]=protect(selected[key]['sql'])
            out.append(dict(id=x['id'],db=db,extra=extra,guards=guards))
    return out

def run(work,panel,m,n):
    t=time.monotonic()
    mapping,info,expected=mappings(panel,m)
    requests=work/f'{panel}test_{m}.jsonl'
    assert checksum(requests)==info['file_sha']
    assert [(r['id'],digest(r['prompt'])) for r in read(requests)]==list(expected.items())
    gen=generation(panel,m,info,expected)
    import json
    manifest=json.loads((OLD/panel/'manifest.json').read_text())
    assert checksum(work/panel/'public.jsonl')==manifest['public']
    groups={}
    for item,r,x in zip(read(work/panel/'public.jsonl'),base(panel,m),mapping,strict=True):
        assert set(item)=={'id','db','schema','question'}
        groups.setdefault(item['db'],[]).append((item,r,x,{k:gen[k] for k in keys(x)}))
    jobs=[(work,panel,db,g[i:i+10]) for i in range(0,max(map(len,groups.values())),10)
          for db,g in groups.items() if i<len(g)]
    with ProcessPoolExecutor(n) as pool:
        out=[r for group in pool.map(job,jobs) for r in group]
    out.sort(key=lambda t:t['id'])
    assert [r['id'] for r in out]==list(range(info['n']))
    freeze(ROOT/'decisions'/f'{panel}_{m}.jsonl.gz',out)
    print(panel,m,len(out),'new requests',len(gen),'new SQL',sum(len(r['extra']) for r in out),'seconds',round(time.monotonic()-t,1),flush=True)

if __name__=='__main__':run(Path(sys.argv[1]),sys.argv[2],sys.argv[3],int(sys.argv[4]))
