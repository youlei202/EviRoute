"""Offline audit of the registered trials. No connection to either model or server."""
from collections import Counter
from pathlib import Path
from unittest.mock import patch
import json
import sys

from phase5_rq1_prepare import (DESIGN, LOCAL, OUT as RQ1, ROOT, check, connect,
                                digest, read, rows, task_from, write)
import t893d_method as m

OUT=DESIGN.parent/'phase5_agent'
RAW=OUT/'raw'
REGISTRY = ROOT/'local/phase5_agent/registry.json'


def validate_before(folder):
    initial=set()
    failures=set()
    calls=set()
    for line in (folder/'before.sha256').read_text().splitlines():
        expected,key=line.split('  ',1)
        p=folder/key
        if key.startswith('collection/p51'):
            failed=folder/'precall_failures'/p.name
            if failed.exists():
                v=read(failed)
                assert v['turns']==[] and 'lock_configuration' in v['missing']['message']
                failures.add(p.stem)
                p=failed
            else:
                initial.add(p.stem)
        if key.startswith('studies/replies/'):
            if p.suffix=='.started':
                calls.add(p.stem)
            continue
        if key.startswith('studies/'):
            p=ROOT/key
        assert expected==digest(p.read_bytes()),key
    assert len(initial)==290 and len(failures)==12 and len(calls)==793
    return initial,failures,calls


def inputs():
    check()
    assert m.check()=='1e2535ea542e45965f748a9a274e307061040b7c4fa802d4d0344d454b79f06b'
    prompts=read(RQ1/'prompts.json')
    snapshots=read(RQ1/'snapshots.json')
    requests={}
    for row in rows('inputs.csv'):
        state=row['state']
        task,_=task_from(prompts[row['request']])
        path=LOCAL/(state+'.duckdb')
        assert digest(path.read_bytes())==snapshots[state]['sha256']
        assert digest(task.text.encode())==row['sql_sha256']
        requests[state]=m.Request('report',task.text,task.roster,task.keys)
    return requests


def normalized(x):
    return json.dumps(x,sort_keys=True,allow_nan=False)


def replay(db,req,r,record,count):
    slot=r['slot']
    tr=record['trace']
    assert tr['setup_reads']==1 and tr['setup_ns']>0
    assert record['started']<record['ended']
    assert len(record['turns'])==len(tr['steps'])<=9
    turns=iter(zip(record['turns'],tr['steps'],strict=True))
    calls=[]
    differences=[]
    def recorded(packet):
        turn,step=next(turns)
        model=step['model']
        assert turn['address']==model['address']==m.base.digest(packet)
        assert turn['finish']==model['finish']
        assert model['finish']=='stop' or model['content'] is None
        key=digest(packet['slot'].encode())
        calls.append(key)
        assert len(set(calls))==len(calls)
        return model

    # Replay the SQL on the same immutable database. Keep the original observation
    # for the next turn even when an unordered result has a different row order.
    execute=m.base.execute
    def replay_sql(*args,**kwargs):
        old=tr['steps'][len(calls)-1]
        live=execute(*args,**kwargs)
        assert live.keys()=={'reply','host','meter','paid','db_ns'}
        assert old['db_ns']>0
        for field in ('host','meter','paid'):
            assert normalized(old[field])==normalized(live[field]),(slot,field)
        a,b=old['reply'],live['reply']
        if normalized(a)!=normalized(b):
            reason='different'
            if not a.get('ok') and not b.get('ok'):
                reason='error_text'
            elif a.get('ok') and b.get('ok') and a['columns']==b['columns']:
                if sorted(map(normalized,a['rows']))==sorted(map(normalized,b['rows'])):
                    reason='order'
                elif a['truncated'] and b['truncated']:
                    reason='truncated_prefix'
            differences.append([old['id'],reason])
        return {k:old[k] for k in live}

    with patch.object(m.base,'execute',replay_sql):
        rebuilt=m.investigate(db,req,arm=r['arm'],model=r['model'],seed=int(r['seed']),
                              slot=slot,call=recorded,count=count)
    assert next(turns,None) is None
    rebuilt['setup_ns']=tr['setup_ns']
    assert m.base.digest(rebuilt)==m.base.digest(tr),slot
    assert tr['generated']<=32768 and tr['paid']<=8
    return calls,differences


def verify(folder=RAW,partial=False):
    requests=inputs()
    initial,failures,original=validate_before(folder)
    counter=m.base.setup()
    schedule={r['slot']:r for r in rows('agent.csv')}
    trials={p.stem:p for p in (folder/'collection').glob('p51-*.json')}
    assert trials.keys()==(initial if partial else schedule.keys())
    seen=set()
    prior=set()
    audit={}
    for slot,path in sorted(trials.items()):
        r=schedule[slot]
        record=read(path)
        assert record['task']==r and 'missing' not in record
        req=requests[r['state']]
        with connect(LOCAL/(r['state']+'.duckdb')) as db:
            ids,diff=replay(db,req,r,record,counter)
        assert not seen.intersection(ids)
        seen.update(ids)
        if slot in initial:
            prior.update(ids)
        audit[slot]=dict(batch='original' if slot in initial else 'pre_call' if slot in failures else 'pending',
                         calls=len(ids),replay_differences=diff)
    assert prior==original
    if not partial:
        assert len(trials)==552
        assert seen==set((folder/'call_ids.txt').read_text().splitlines())
        assert len(seen)==len((folder/'call_ids.txt').read_text().splitlines())
        for p in (folder/'collection').glob('environment*.json'):
            host=read(p)
            assert host['method']==m.check()
            for name,sig in host['files'].items():
                assert digest((ROOT/'studies'/name).read_bytes())==sig,name
    print('positions',len(trials),'distinct calls',len(seen),'replay differences',
          Counter(reason for v in audit.values() for _,reason in v['replay_differences']))
    return audit


if __name__=='__main__':
    if sys.argv[1:] == ['--first']:
        verify(ROOT/'local/phase5_agent/first',True)
    else:
        fresh=verify()
        path=OUT/'verification.json'
        if path.exists():
            assert set(fresh)==set(read(path))
        else:
            write(path,fresh)
