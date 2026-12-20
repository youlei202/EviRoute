"""Reference only. Enumerate SQL rewrites and replay every version before scoring."""
from phase5_rq1_prepare import (LOCAL, OUT, DESIGN, check, connect, digest, read, task_from, write)
from t73_replay import quote
from t84 import sql
from t893b_check import independent
from t893b_inputs import parse, variants
from pathlib import Path


def prepare_reference():
    check()
    for n, expected in read(OUT/'ready.json').items():
        assert digest((OUT/n).read_bytes()) == expected
    inventory = read(OUT/'snapshots.json')
    prompts = read(OUT/'prompts.json')
    old = read(DESIGN.parent/'t810/checks.json')['states']
    results, versions = {}, {}
    for state, entry in inventory.items():
        path = LOCAL / (state+'.duckdb')
        assert digest(path.read_bytes()) == entry['sha256']
        with connect(path) as db:
            for req in entry['requests']:
                task, _ = task_from(prompts[req])
                order = [digest(sql(parse(v)).encode()) for v in variants(task.text)]
                assert versions.setdefault(req, order) == order
                keys = ','.join(map(quote,task.keys))
                nonnull = ' AND '.join(quote(k)+' IS NOT NULL' for k in task.keys)
                n, unique, valid = db.execute(f'SELECT count(*),count(distinct ({keys})),'
                    f'count(*) FILTER(WHERE {nonnull}) FROM {quote(task.roster)}').fetchone()
                assert n == valid == unique
                answer = independent(db, task, n)
                db.execute('DROP TABLE ref_ledger')
                if state in old:
                    prior = old[state]
                    assert n == prior['rows'] and digest(task.text.encode()) == prior['request_sha256']
                    labels = sorted(prior['receipt'],key=lambda v:0 if v=='current' else int(v.split(':')[0]))
                    assert answer == [prior['receipt'][k] for k in labels]
                else:
                    assert state.startswith('W') and n == 2
                results.setdefault(req,{})[state] = {'n':n,'after':[r['after'] for r in answer]}
        if state in old:
            print(state, 'verified', flush=True)
    assert set(old) == {s for s in inventory if not s.startswith('W')}
    assert sum(map(len,results.values())) == 1047
    write(OUT/'reference.json',dict(versions=versions, states=results))
    print('Replayed',sum(len(v['after']) for g in results.values() for v in g.values()))


if __name__=='__main__':
    prepare_reference()
