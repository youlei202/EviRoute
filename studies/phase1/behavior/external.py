"""One case per external table before subsampling. Paid raw fields stay out of distributed logs."""
import argparse,hashlib
from backend import P,Path,digest,js,lines,MODELS,LocalModel
from trials import query,prepare,mark,receipts,PRE,STOP
EXPECTED='31026e7808745b0282fee174a34ef3e7943c811c65aaa60170a359f1245837a9'
def select(path):
    assert hashlib.sha256(path.read_bytes()).hexdigest()==EXPECTED
    distinct={}
    for c in sorted(lines(path),key=lambda c:hashlib.sha256(c['case_id'].encode()).hexdigest()):
        distinct.setdefault(c['case_id'].rsplit('#column',1)[0],c)
    assert len(distinct)==119
    return list(distinct.values())[:100]
def run(model,cases):
    work=[]
    for c in cases:
        assert (len(c['locations']),c['budget'],c['preview_cost'],c['verify_cost'])==(10,66,47,19)
        assert sum(u['observed']!=u['expected'] for u in c['verify'])==1
        for order in [0,1]:
            for a in ('natural','seen','delayed'):
                r=prepare(c,order,a)
                if a!='natural':mark(r,PRE,c['preview_cost'])
                work.append((c,r))
    for _ in range(5):
        todo=[]
        for c,r in work:
            if r['done']:continue
            req=query(c,r)
            if req is None:r['done']=True
            else:todo.append((c,r,*req))
        if not todo:break
        replies=model.run([x[2] for x in todo])
        for (c,r,req,allowed),idx in zip(todo,replies):
            cmd=allowed[idx]
            r['prompt_keys'].append(digest(req))
            mark(r,cmd,c['preview_cost'] if cmd==PRE else c['verify_cost'] if cmd!=STOP else 0)
            if cmd==STOP:r['done']=True
    for c,r in work:
        assert r.pop('done')
        if r['arm']!='natural':assert r['steps'][0]==PRE and len(r['steps'])==2
        vs=[u['VERIFY'] for u in receipts(c,r) if 'VERIFY' in u]
        v=next((x for x in vs if x['observed']!=x['expected']),None)
        r['proof_hash']=digest(v) if v else None
        r['F']=int(bool(v))
    return [r for c,r in work]
if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('model',choices=MODELS)
    a.add_argument('source',type=Path)
    a.add_argument('--models',type=Path)
    a.add_argument('--out',type=Path,default=P/'external')
    opt=a.parse_args()
    opt.out.mkdir(exist_ok=True,parents=True)
    data=select(opt.source)
    engine=LocalModel(opt.model,opt.out,opt.models)
    rows=run(engine,data)
    assert len(rows)==600 and len(engine.db)==len(engine.used)
    p=opt.out/(opt.model+'-trials.jsonl')
    payload=''.join(js(r)+'\n' for r in rows)
    if p.exists():assert p.read_text()==payload
    elif opt.models:p.write_text(payload)
    else:raise FileNotFoundError(p)
    print(p.name,len(rows),flush=True)
