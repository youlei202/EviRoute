"""Check ownership of all slots and support the recovery audit independently of grading."""
import csv
from collections import Counter
from pathlib import Path
from phase5_agent_verify import RAW, OUT, rows, read, digest, validate_before, ROOT, write


def audit():
    first,precall,calls=validate_before(RAW)
    for line in (RAW/'collection.sha256').read_text().splitlines():
        sig,name=line.split('  ',1)
        assert digest((RAW/name).read_bytes())==sig
    g=RAW/'gpu2'
    replica=read(g/'environment.json')
    old,new=map(read,sorted((RAW/'collection').glob('environment-*.json')))
    for name,sig in replica['files'].items():
        assert digest((ROOT/'studies'/name).read_bytes())==sig,name
    assert replica['replica']['same_args_except_port']
    assert replica['method']==new['method']==old['method']
    model='gpt-oss-120b'
    assert new[model]==old[model]==dict(replica[model],port=8102)
    assert replica[model]['port']==8103
    roster=rows('agent.csv')
    order=[t['slot'] for t in roster if t['model']==model]
    jobs={p.stem for p in (g/'claims').glob('*.json')}
    assert jobs.isdisjoint(first) and jobs.issubset(order)
    assert jobs=={p.stem for p in (g/'proof').glob('*.json')}
    completed=Counter()
    assignments={}
    sent=set()
    resumed=Counter()
    sessions={}
    for t in roster:
        slot=t['slot']
        name=slot+'.json'
        r=read(RAW/'collection'/name)
        assert r['task']==t and r['trace']['slot']==slot
        assert 0<len(r['turns'])==len(r['trace']['steps'])<=9
        if slot in jobs:
            a,b=read(g/'claims'/name),read(g/'proof'/name)
            assert a['task']==t and (a['gpu'],a['port'])==(2,8103)
            assert a['claimed_ns']<=b['checked_ns']<=int(r['started']*1e9)+1000
            assert len(set(b['earlier']))>2
            assert all(order.index(z)<order.index(slot) for z in b['earlier'])
        device=2 if slot in jobs else int(t['model']==model)
        completed[device]+=1
        if slot not in first:
            resumed[device]+=1
            sessions.setdefault((device//2,t['state']),[]).append((r['started'],r['ended']))
        assignments[slot]=dict(gpu=device,origin='original' if slot in first else
                               'before_call_failure' if slot in precall else 'unstarted')
        for i in range(len(r['turns'])):
            key=digest(f"t893d-{slot}-{t['model']}-{t['arm']}-{t['seed']}-{i}".encode())
            assert key not in sent and ((key in calls)==(slot in first))
            sent.add(key)
    assert sent==set((RAW/'call_ids.txt').read_text().splitlines())
    assert len(sent)==len((RAW/'call_ids.txt').read_text().splitlines())
    for sessions_on_file in sessions.values():
        seq=sorted(sessions_on_file)
        assert all(x[1]<=y[0] for x,y in zip(seq,seq[1:]))
    print('total',completed,'resumed',resumed,'unique calls',len(sent))
    return assignments


if __name__=='__main__':
    result=audit()
    dest=OUT/'ownership.json'
    if dest.exists():
        assert read(dest)==result
    else:
        write(dest,result)
