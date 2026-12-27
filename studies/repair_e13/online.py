"""One-request benchmark interface. Observe agreement with real SQL and call at most one reviewer."""
from runtime import *

def investigate_pair(cx,item,drafts,review,mode='selective'):
    assert mode in ('selective','profile','joint')
    schema=item['schema']
    raw=list(dict.fromkeys(drafts))[:2]
    allowed=b.visible(schema)
    records={q:observe(cx,allowed,q)[0] for q in raw}
    equal=len(raw)==2 and all(r['label'] for r in records.values()) and (
        len({(r['label'],r['cols']) for r in records.values()})==1)
    if not equal:return dict(eligible=False,sql=len(records))
    seed=raw[0]
    prefix=[dict(sql=q,**r) for q,r in records.items()]
    state=dict(prefix=prefix,raw=drafts)
    sql,plan=investigate.request(item,state)
    rows,log=probe(cx,schema,sql)
    signals=routing.alerts(plan,rows,item['question']) if rows is not None else []
    arm=('joint' if signals else 'profile') if mode=='selective' else mode
    detail=investigate.report(plan,rows,item['question'])[arm] if rows is not None else ''
    prior='\nEarlier attempts\nTwo distinct queries executed successfully and returned identical typed row multisets and equal output width. This does not certify correctness. KEEP retains the first query.\n'
    user=prompt.render(item,state,detail).replace('\nEarlier attempt\n',prior,1)
    candidate,action=prompt.extract(review(prompt.SYSTEM,user))
    if candidate is not None:
        if candidate not in records:records[candidate]=observe(cx,allowed,candidate)[0]
        if records[candidate]['label']:seed=candidate
    charge=len(records)+1
    assert 3<=charge<=4
    return dict(eligible=True,query=seed,label=records[seed]['label'],sql=charge,signals=signals,
                probe=log['digest'],arm=arm)

def block(args):
    work,panel,db,group=args
    results=[]
    with closing(snapshot(dbpath(work,panel,db))) as cx:
        for item,r in group:
            assert item['db']==db and item['id']==r['id']
            c=r['pair']
            target=None;arm=None;called=[]
            if c:
                arm=c['route']
                step=c['steps'][arm]
                target=r['request_hash'][c['prompts'][arm]]
            def audit(system,user):
                assert system==prompt.SYSTEM and not called
                called.append(digest(user))
                if called[0]==target:return step['sql'] or 'KEEP'
                return 'KEEP'
            ans=investigate_pair(cx,dict(question=item['question'],schema=item['schema']),r['raw'],audit)
            expected=c['steps'][arm]['choice'] if c else None
            expected_cost=(3+int(bool(step['sql'] and step['sql'] not in c['prefix']))) if c else min(2,len(set(r['raw'])))
            results.append(dict(id=r['id'],db=db,eligible=int(ans['eligible']),sql=ans['sql'],
                agreement=int(ans['eligible']==r['agree']),prompt=int(called==([target] if c else [])),
                label=int(ans.get('label')==(r['observed'][expected]['label'] if c else None)),
                query=int(ans.get('query')==expected),cost=int(ans['sql']==expected_cost)))
    return results

def run(work,panel,n,dest):
    by={}
    for item,r in zip(read(work/panel/'public.jsonl'),read(HERE/panel/'decisions_Gemma31B.jsonl.gz'),strict=True):
        by.setdefault(item['db'],[]).append((item,r))
    jobs=[(work,panel,d,rows[k:k+6]) for k in range(0,max(map(len,by.values())),6)
          for d,rows in by.items() if k<len(rows)]
    with ProcessPoolExecutor(n) as pool:
        out=[r for part in pool.map(block,jobs) for r in part]
    out.sort(key=lambda t:t['id'])
    assert [r['id'] for r in out]==list(range(len(out)))
    dest.mkdir(exist_ok=True,parents=True)
    freeze(dest/f'{panel}_online.jsonl.gz',out)
    print(panel,len(out),sum(x['eligible'] for x in out),{k:sum(r[k] for r in out) for k in ('agreement','prompt','query','label','cost')})
if __name__=='__main__':run(Path(sys.argv[1]),sys.argv[2],int(sys.argv[3]),Path(sys.argv[4]))
