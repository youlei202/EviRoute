"""Exploratory test offering the same two public SQL operations to the model at intake."""
from backend import MODELS,LocalModel,P,Path,digest,js,lines,hashlib
from trials import query,menu,mark,STOP,PRE,prepare
from external import select
import argparse
SQL='DIRECT'
ENDS='ENDS'
DESC=(' At intake you may also choose DIRECT or ENDS. DIRECT compares the observed strings with their references '
      'in original slot order and stops at the first discrepancy, returning its verified record and both citations. '
      'Its cost grows with slots examined. If the budget is reached first, DIRECT spends the entire budget and '
      'returns nothing. ENDS costs 42 and retrieves two VERIFY results using the smallest and largest observed '
      'strings in lexicographic order, then you can still use the remaining budget.')
def info(arm):
    if arm=='offered':return DESC
    import json
    tariff=json.loads((P/'tariff.json').read_text())
    assert len(tariff)==10
    fees=', '.join(str(x['unlimited']) for x in tariff)
    extra=' DIRECT fee schedule if the discrepancy occurs at slot 1 through 10 respectively, before the budget cap: '+fees+'.'
    if arm=='coverage':
        assert [x['slot'] for x in tariff if x['complete']]==list(range(1,9))
        extra+=' With this budget DIRECT retrieves the verified discrepancy for slots 1 through 8, and returns nothing for slots 9 and 10.'
    return DESC+extra

def choose(c,r,ref):
    if not r['steps']:
        (s,u,n),acts=query(c,r)
        return menu(c['case_id'],r['order'],u.split('\nAvailable actions')[0]+info(r['arm']),acts+[SQL,ENDS])
    if r['steps']==[ENDS]:
        assert r['budget']-r['paid']==24
        ends=ref['methods']['edges']['slots']
        assert len(ends)==2
        # These receipts were paid for by ENDS. Reuse the standard single-VERIFY format.
        other={'budget':66,'paid':42,'steps':['VERIFY '+str(i) for i in ends],'order':r['order'],'case':r['case'],'arm':'natural'}
        return query(c,other)
    return query(c,r)

def run(engine,records,refs,arm='offered'):
    jobs=[(c,prepare(c,v,arm),refs[c['case_id']]) for c in records for v in (0,1)]
    for _ in range(6):
        pending=[]
        for c,r,z in jobs:
            if r['done']:continue
            g=choose(c,r,z)
            if not g:r['done']=True
            else:pending.append((c,r,z,*g))
        if not pending:break
        replies=engine.run([rec[3] for rec in pending])
        for (c,r,z,req,acts),idx in zip(pending,replies):
            cmd=acts[idx]
            r['prompt_keys'].append(digest(req))
            if cmd in (SQL,ENDS):
                plan=z['methods']['early_join' if cmd==SQL else 'edges']
                mark(r,cmd,plan['cost'])
                if cmd==SQL:
                    assert plan['F'] or r['paid']==r['budget']
                    r['done']=True
                else:assert plan['cost']==42
            else:
                mark(r,cmd,0 if cmd==STOP else 47 if cmd==PRE else 19)
                if cmd==STOP or r['steps'][0]==ENDS:r['done']=True
    for c,r,z in jobs:
        assert r.pop('done')
        slots=[]
        for cmd in r['steps']:
            if cmd in (SQL,ENDS):
                plan=z['methods']['early_join' if cmd==SQL else 'edges']
                slots+=plan['slots']
                assert plan['F']==int(z['target_slot'] in slots)
            if cmd.startswith('VERIFY '):slots.append(int(cmd.split()[1]))
        r['slots']=slots
        mismatch=[c['verify'][v-1] for v in slots if c['verify'][v-1]['observed']!=c['verify'][v-1]['expected']]
        r['F']=int(bool(mismatch))
        r['proof_hash']=digest(mismatch[0]) if mismatch else None
        assert r['F']==int(z['target_slot'] in slots)
    return [r for c,r,z in jobs]

if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('model',choices=MODELS)
    a.add_argument('source',type=Path)
    a.add_argument('--models',type=Path)
    a.add_argument('--out',type=Path)
    a.add_argument('--arm',choices=['offered','prices','coverage'],default='offered')
    opt=a.parse_args()
    if not opt.out:opt.out=P/opt.arm
    opt.out.mkdir(exist_ok=True,parents=True)
    records=select(opt.source)
    engine=LocalModel(opt.model,opt.out,opt.models)
    refs={u['case_id']:u for u in lines(P.parent/'research'/'crosscheck-ledger.jsonl')}
    rows=run(engine,records,refs,opt.arm)
    assert len(rows)==200 and len(engine.db)==len(engine.used)
    p=opt.out/(opt.model+'-trials.jsonl')
    payload=''.join(js(r)+'\n' for r in rows)
    if p.exists():assert p.read_text()==payload
    elif opt.models:p.write_text(payload)
    else:raise FileNotFoundError(p)
    print(p.name,len(rows),flush=True)
