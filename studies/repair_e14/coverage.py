"""Schema-only feasibility diagnostic, declared separately from the primary analysis."""
import json,sys
from pathlib import Path
from collections import Counter
from receipts import ROOT,OLD,read,sha,meta,PANELS,MODELS,mappings

def derive(work):
    sys.path.insert(0,str(OLD))
    from runtime import investigate as inv
    data={}
    for p in PANELS:
        src=work/p/'public.jsonl'
        manifest=meta(OLD/p/'manifest.json')
        assert sha(src)==manifest['public']
        dbs={}
        for x in read(src):
            db=x['db']
            names=inv.schema_of(x['schema'])
            t=len(names)
            width=max(map(len,names.values()))
            item=dict(tables=t,widest=width,fits=int(t<=inv.TABLES and width<=inv.WIDTH))
            assert dbs.setdefault(db,item)==item
        assert set(dbs)==set(manifest['databases'])
        data[p]=dbs
    return data

def verify(data):
    for p in PANELS:
        manifest=meta(OLD/p/'manifest.json')
        assert set(data[p])==set(manifest['databases'])
        for m in MODELS:
            xs=mappings(p,m)[0]
            for x in xs:
                db=data[p][x['db']]
                assert db['fits']==int(db['tables']<=6 and db['widest']<=24)
                for k in ('main','pair'):
                    if k in x and db['fits']:
                        assert x[k]['kind']!='set'
                        assert x[k]['hashes']['Q']==x[k]['hashes']['B']
    return True

def evaluate(folder):
    from score import load,compare,save,structure
    dbs=meta(ROOT/'dimensions.json')
    verify(dbs)
    rows=[]
    for p in PANELS:
        for m in MODELS:
            main,pair=load(p,m)
            for task,part,safe in [('main',main,1),('agree_nonempty',[x for x in pair if x['agree_nonempty']],0)]:
                for fit in (1,0):
                    sub=[x for x in part if dbs[p][x['db']]['fits']==fit]
                    arms=('safe_C','safe_Q') if safe else ('C','Q')
                    eff=compare(sub,*arms)
                    plan=structure(sub,safe)
                    rows.append(dict(panel=p,model=m,subset=task,fits=fit,**eff,
                          changed_set=plan['changed_set'],order_only=plan['order_only'],
                          set_net=plan['set_net'],order_net=plan['order_net']))
    save(folder/'capacity.csv',rows)
if __name__=='__main__':
    data=derive(Path(sys.argv[1]))
    assert verify(data)
    from runtime import packet
    packet(ROOT/'dimensions.json',data)
    for p,panel in data.items():print(p,Counter(x['fits'] for x in panel.values()))
