"""Exploratory menu sensitivity. Keep the primary answers untouched."""
import argparse, sys, json, re
from backend import P,Path,digest,js,lines,MODELS,LocalModel
from trials import query,prepare,mark,receipts,PRE,STOP
ENDS='ENDS'

def commands(c,r):
    m=query(c,r)
    if m is None:return
    (system,user,n),acts=m
    system=system.split('Choose ONE')[0]+'Output ONE exact available command only, with its slot number if needed. No explanation or formatting.'
    user=user.split('\nAvailable actions (choose one letter):')[0]
    if r['arm']=='open' and not r['steps']:
        user+=' ENDS (cost 42) precommits two indexed VERIFY lookups, one at the smallest and one at the largest observed string (lexicographic order), then stops to report.'
        acts.insert((len(acts)+1)//2,ENDS)
        if r['order'] and len(acts)%2==0:
            acts.remove(ENDS)
            acts.insert((len(acts)-1)//2,ENDS)
    return (system,user+'\nAvailable commands:\n'+'\n'.join(acts),0),acts

def extremes():
    sys.path.insert(0,str(P.parent/'research'))
    import cases
    z={}
    for name in cases.FIELDS:
        for key,b in cases.batches(name).items():
            if sum(x!=y for s,i,x,y,k,t in b)!=1:continue
            db=cases.database(b)
            proofs=[]
            for order in ['ASC','DESC']:
                rec,cost=cases.execute(db,cases.AUDIT+' ORDER BY d.val '+order+' LIMIT 1')
                assert cost==21
                proofs.extend(cases.receipt(x) for x in rec)
            db.close()
            z[name+'/'+key]=proofs
    return z

def run(model,cases,table):
    work=[]
    for c in cases:
        for order in [0,1]:
            for a in ('natural','seen','delayed','open'):
                r=prepare(c,order,a)
                if a in ('seen','delayed'):mark(r,PRE,c['preview_cost'])
                work.append((c,r))
    for _ in range(32):
        todo=[]
        for c,r in work:
            if r['done']:continue
            req=commands(c,r)
            if req is None:r['done']=True
            else:todo.append((c,r,*req))
        if not todo:break
        replies=model.run([x[2] for x in todo])
        for (c,r,req,allowed),answer in zip(todo,replies):
            cmd=answer.strip()
            r['prompt_keys'].append(digest(req))
            if cmd not in allowed:cmd='INVALID'
            cost=42 if cmd==ENDS else c['preview_cost'] if cmd==PRE else c['verify_cost'] if cmd.startswith('VERIFY ') else 0
            mark(r,cmd,cost)
            if cmd in ('INVALID',STOP,ENDS):r['done']=True
    for c,r in work:
        assert r.pop('done')
        if r['steps'][0]==ENDS:vs=table[r['case']]
        else:vs=[c['verify'][int(x.split()[1])-1] for x in r['steps'] if x.startswith('VERIFY ')]
        r['proof']=next((u for u in vs if u['observed']!=u['expected']),None)
        r['F']=int(bool(r['proof']))
    return [r for c,r in work]

if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('model',choices=MODELS)
    a.add_argument('--models',type=Path)
    a.add_argument('--out',type=Path,default=P/'probes')
    opt=a.parse_args()
    opt.out.mkdir(exist_ok=True,parents=True)
    table=extremes() if not (P/'ends.json').exists() else json.loads((P/'ends.json').read_text())
    if not (P/'ends.json').exists():(P/'ends.json').write_text(js(table)+'\n')
    assert len(table)==70
    model=LocalModel(opt.model,opt.out,opt.models)
    rows=run(model,lines(P.parent/'research'/'cases.jsonl'),table)
    assert len(rows)==560 and len(model.db)==len(model.used)
    p=opt.out/(opt.model+'-calls.jsonl')
    data=''.join(js(r)+'\n' for r in rows)
    if p.exists():assert p.read_text()==data
    elif opt.models:p.write_text(data)
    else:raise FileNotFoundError(p)
    print(p.name,len(rows),flush=True)
