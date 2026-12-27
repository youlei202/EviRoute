"""Reissue SQL for every distinct non-null new review proposal, independently of scoring."""
import sys,json,time
from pathlib import Path
from collections import Counter
from receipts import ROOT,OLD,GROUPS,read,sha,mappings,generation,base,keys,observations,digest,meta
sys.path.insert(0,str(OLD))
from runtime import dbpath,snapshot,closing,ProcessPoolExecutor,freeze,packet
from runtime import observe,b,preserve

def block(arg):
    work,panel,db,group=arg
    out=[]
    with closing(snapshot(dbpath(work,panel,db))) as cx:
        for i,schema,sqls in group:
            assert db==schema['db'] and i==schema['id']
            allowed=b.visible(schema['schema'])
            for sql,expected,reused in sqls:
                t=time.monotonic()
                got=observe(cx,allowed,sql)[0]
                out.append(dict(id=i,db=db,sql_sha=digest(sql),archived=int(reused),
                        same=int(got['label']==expected['label']),same_width=int(got['cols']==expected['cols']),
                        same_order=int(got['order']==expected['order']),same_failure=int(got['failure']==expected['failure']),
                        actual_failure=got['failure'],original_failure=expected['failure']))
    return out

def run(work,panel,m,workers):
    maps,info,wanted=mappings(panel,m)
    gen=generation(panel,m,info,wanted)
    outdir=ROOT/'replay'
    outdir.mkdir(exist_ok=True)
    data=read(ROOT/'decisions'/f'{panel}_{m}.jsonl.gz')
    groups={}
    assert sha(work/panel/'public.jsonl')==meta(OLD/panel/'manifest.json')['public']
    for x,r,z,item in zip(maps,base(panel,m),data,read(work/panel/'public.jsonl'),strict=True):
        assert len({(i['id'],i['db']) for i in (r,z,item,x)})==1
        obs=observations(r,z)
        statements=list(dict.fromkeys(gen[t]['sql'] for t in keys(x) if gen[t]['sql']))
        c=r['main']
        prefix=[dict(sql=q,**r['observed'][q]) for q in c['prefix']]
        for key in x['main']['ids'].values():
            if key=='frozen':continue
            assert z['guards'][key]==preserve.protect(item['question'],prefix,r['tags'],r['seq'],gen[key]['sql'])
        if statements:groups.setdefault(r['db'],[]).append((r['id'],item,[(q,obs[q],q in r['observed']) for q in statements]))
    jobs=[(work,panel,d,g[i:i+5]) for i in range(0,max(map(len,groups.values())),5)
         for d,g in groups.items() if i<len(g)]
    with ProcessPoolExecutor(workers) as pool:
        out=[v for part in pool.map(block,jobs) for v in part]
    out.sort(key=lambda t:(t['id'],t['sql_sha']))
    diff={x['id'] for x in out if not all(x[k] for k in ('same','same_width','same_order','same_failure'))}
    check=[v for d,g in groups.items() for v in block((work,panel,d,[item for item in g if item[0] in diff])) if v['id'] in diff]
    print(panel,m,len(out),'queries',len(diff),'mismatching questions on parallel replay',
            sum(not v['same'] for v in check),'persistent label changes',flush=True)
    freeze(outdir/f'{panel}_{m}.jsonl.gz',out)
    packet(outdir/f'{panel}_{m}.json',check)
if __name__=='__main__':run(Path(sys.argv[1]),sys.argv[2],sys.argv[3],int(sys.argv[4]))
