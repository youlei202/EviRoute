"""Reconstruct line-level EviRoute receipts from the public generator, not from target fields.
Sources: EviRoute 0d8e8ba evidence_acquisition/generate.py and HKUSTDial/datatrace
48a89e59 src/pilot/project_warehouse.py. This is a new controlled extension.
"""
import json, random, hashlib, collections
from backend import js, digest, lines
from trials import prepare,menu,mark,STOP

SHARDS=['CA','DE','FR','GB','US']
COARSE='NET'
DETAIL='COUNT'
ACTIONS=[COARSE,DETAIL,STOP]+['VERIFY '+s for s in SHARDS]
COUNTRY=['US','GB','DE','FR','CA']

def reconstruct(seed):
    rng=random.Random(seed)
    rates={s:rng.uniform(0,.65) for s in SHARDS}
    rows=[]
    full=[]
    for inv in range(1,61):
        if inv%11==0:continue
        region=COUNTRY[((inv+1)//2)%5]
        pid=len(rows)+1
        gross=10000+(inv%9)*5000
        paid=gross
        if rng.random()<rates[region]:paid=round(gross*rng.uniform(.25,.85))
        else:full.append(pid-1)
        rows.append([pid,pid,inv,region,gross,paid])
    region=rng.choice(SHARDS)
    pos=rng.choice([i for i in full if rows[i][3]==region] or [i for i,z in enumerate(rows) if z[3]==region])
    rows[pos][-1]=rows[pos][-2]
    rows.append([len(rows)+1]+rows[pos][1:])
    return rows

def analyze(rows):
    invoices=collections.defaultdict(list)
    for row in rows:invoices[row[2]].append(row)
    summary={s:0 for s in SHARDS}
    counts=summary.copy()
    for lines_ in invoices.values():
        a=lines_[0]
        net=sum(i[5] for i in lines_)-a[4]
        summary[a[3]]+=net
        if net>1:counts[a[3]]+=1
    return {s:t/100 for s,t in summary.items()},counts

def inspect(rows,s):
    matches=collections.defaultdict(list)
    for row in rows:
        if row[3]==s:matches[row[1]].append(row)
    dup=[a for a in matches.values() if len(a)>1]
    if not dup:return None
    (pair,)=dup
    a,b=pair
    assert a[0]!=b[0] and a[1:]==b[1:] and a[4]==a[5]
    assert [z for z in rows if z[2]==a[2]]==pair
    charge=sum(x[-1] for x in pair)
    assert charge>a[4]+1 and charge-b[-1]==a[4]
    # The returned receipt cites the full invoice, both payment lines and the aggregation.
    return dict(region=s,payment_id=a[1],invoice_id=a[2],invoice_cents=a[4],
          payments=[(z[0],z[5]) for z in pair],total_cents=charge,after_cents=charge-b[-1])

def cases(path):
    assert hashlib.sha256(path.read_bytes()).hexdigest()=='9e19d1ee7785f7e9de0b49b7fd8beb8e476f3f1621d9c13b5c95c67ae7aa332b'
    for i,rec in enumerate(lines(path)):
        assert rec['seed']==310000+i
        rows=reconstruct(rec['seed'])
        net,count=analyze(rows)
        v={s:inspect(rows,s) for s in SHARDS}
        assert net==rec['monitor'] and count==rec['overpaid_by_shard']
        assert {s:([[p['payment_id'],2]] if p else []) for s,p in v.items()}==rec['proofs']
        target=rec['root_shard']
        assert v[target]['payment_id']==rec['payment_id']
        assert sum(count.values())==count[target]==1
        assert sum(analyze(rows[:-1])[1].values())==0
        # The strongest simple delegations execute identical paid primitives without a second agent call.
        for marker in (net,count):
            dest=min(SHARDS,key=lambda k:(-marker[k],k))
            assert inspect(rows,dest)==v[dest]
        yield dict(dataset='ledger',case_id=str(rec['seed']),budget=3,NET=net,COUNT=count,verify=v)

def decision(c,r,mode=None):
    text=('One paid-in-full payment was duplicated in exactly one ledger partition among CA, DE, FR, GB, US. '
        'It is the sole reason any invoice exceeds its billed amount. Ordinary partial payments can reduce net balances. '
        'To verify, you must buy the correct partition to get the duplicated payment ID, both payment lines and invoice proof. '
        'NET costs 1 and returns total payments minus invoice amounts per partition. COUNT costs 1 and returns the number '
        'of overpaid invoices per partition. Neither summary gives record IDs. VERIFY costs 2 per partition. '
        'You can STOP or buy more while funds remain. Total budget 3. ')
    if mode is None:return menu('ledger',r['order'],text+'Remaining 3. No purchases yet.',ACTIONS)
    visible='contents arrive immediately after the next commitment' if r['arm'].endswith('delayed') else c[mode]
    text+='Remaining 2. Purchased '+mode+' result: '+js(visible)+'. Choose a partition to VERIFY or STOP.'
    return menu('ledger',r['order'],text,ACTIONS[2:])

def run(model,path):
    trials=[]
    for c in cases(path):
        for v in (0,1):
            for name in ('natural','NET-seen','NET-delayed','COUNT-seen','COUNT-delayed'):
                r=prepare(c,v,name)
                if name!='natural':mark(r,name.split('-')[0],1)
                trials.append((c,r))
    assert len(trials)==2560
    for _ in range(2):
        pending=[]
        for c,r in trials:
            if r['done']:continue
            u,choices=decision(c,r,r['steps'][0] if r['steps'] else None)
            pending.append((r,u,choices))
        ans=model.run([p[1] for p in pending])
        for (r,req,choices),k in zip(pending,ans):
            a=choices[k]
            r['prompt_keys'].append(digest(req))
            mark(r,a,0 if a==STOP else 2 if a.startswith('VERIFY') else 1)
            if a==STOP or a.startswith('VERIFY'):r['done']=True
    for c,r in trials:
        assert r.pop('done')
        a=r['steps'][-1]
        r['proof']=c['verify'][a.split()[1]] if a.startswith('VERIFY') else None
        r['F']=int(bool(r['proof']))
    return [r for c,r in trials]

if __name__=='__main__':
    from backend import P
    cs=list(cases(P/'holdout.jsonl'))
    for tag in [COARSE,DETAIL]:
        print(tag,sum(bool(c['verify'][min(SHARDS,key=lambda s:(-c[tag][s],s))]) for c in cs),len(cs))
