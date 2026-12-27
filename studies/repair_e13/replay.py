"""Reissue the paid selective path against SQLite with the original E11C single-query interface."""
from runtime import *
import agent
from prompt import SYSTEM
from collections import Counter

def replay_one(cx,item,r):
    main=r['main']
    signals=[] if main['early'] else main['signals']
    arm='joint' if signals else 'profile'
    step=main['steps'][arm]
    expected=step['guarded']
    label=r['observed'][expected]['label'] if expected else None
    budget=len(main['prefix'])+len(main['prior'])
    if not main['early']:
        budget+=len(main['probe'])+int(bool(not step['guard'] and step['sql'] and step['sql'] not in main['prefix']))
    assert budget<=4
    seen=[]
    def replay(system,text):
        assert system==SYSTEM and not seen
        key=main['prompts'][arm]
        seen.append(digest(text))
        if seen[0]!=r['request_hash'][key]:return 'KEEP'
        return step['sql'] or 'KEEP'
    res=agent.repair(cx,item['question'],item['schema'],r['raw'],replay,conservative=True,selective=True)
    assert res['statements']<=4
    expect=[] if main['early'] else [r['request_hash'][main['prompts'][arm]]]
    return dict(id=item['id'],db=item['db'],prompt=int(seen==expect),
                label=int(label==res['label']),route=int(signals==res.get('signals',[])),
                cost=int(res['statements']==budget),real_sql=res['statements'],expected_sql=budget)

def run_batch(job):
    work,panel,db,group=job
    with closing(snapshot(dbpath(work,panel,db))) as cx:
        return [replay_one(cx,item,r) for item,r in group]

def run_live(work,panel,model,workers,out):
    base=HERE/panel
    src=work/panel/'public.jsonl'
    assert checksum(src)==json.loads((base/'manifest.json').read_text())['public']
    by={}
    for item,r in zip(read(src),read(base/f'decisions_{model}.jsonl.gz'),strict=True):
        assert (r['id'],r['db'])==(item['id'],item['db'])
        by.setdefault(item['db'],[]).append((item,r))
    jobs=[(work,panel,d,rows[k:k+4]) for k in range(0,max(map(len,by.values())),4)
          for d,rows in by.items() if k<len(rows)]
    with ProcessPoolExecutor(workers) as pool:
        outrows=[r for group in pool.map(run_batch,jobs) for r in group]
    outrows.sort(key=lambda t:t['id'])
    assert [r['id'] for r in outrows]==list(range(len(outrows)))
    out.mkdir(exist_ok=True,parents=True)
    freeze(out/f'{panel}_{model}.jsonl.gz',outrows)
    print(panel,model,len(outrows),{k:sum(r[k] for r in outrows) for k in ('prompt','route','cost','label')})
    print('differences',[r['id'] for r in outrows if not all(r[k] for k in ('prompt','route','cost','label'))][:40])
if __name__=='__main__':run_live(Path(sys.argv[1]),sys.argv[2],sys.argv[3],int(sys.argv[4]),Path(sys.argv[5]))
