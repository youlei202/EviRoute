"""Recompute RQ2 from the frozen schedule and stored logs without running DuckDB."""
import csv
import json
import math
import tempfile
from pathlib import Path
from collections import defaultdict
from rq_s41_tables import DATA, SEEDS, read_csv, summarize, load, sha


def audit():
    if not __debug__:
        raise ValueError('run without -O')
    with tempfile.TemporaryDirectory() as d:
        summarize(Path(d))
        for name in ('tables.md','states.csv','comparisons.csv','failures.csv','primary.csv'):
            assert sha(Path(d)/name)==sha(DATA/name)
    # Independent reduction by per-state order statistics in integer ns.
    keep = {b['block'] for b in read_csv('timing.csv') if b['phase']=='measured'}
    groups = defaultdict(list)
    for r in read_csv('inputs.csv'):
        groups[r['panel'],r['pipeline']].append(r['state'])
    cost={}
    for seed in SEEDS:
        log=DATA/f'run-{seed}.jsonl'
        elapsed=0
        for rec in map(json.loads,log.read_text().splitlines()):
            elapsed+=rec['cert_ns']
            obs=defaultdict(list)
            for block in rec['blocks']:
                for event in block['events']:
                    assert event['ok']
                    elapsed+=event['elapsed_ns']
                    if block['id'] in keep:
                        obs[event['plan']].append(event['elapsed_ns'])
            for p,values in obs.items():
                assert len(values)==15
                for mode in ['with_cert','without_cert']:
                    v=sorted(values)[7] + (rec['cert_ns'] if mode=='with_cert' else 0)
                    cost[mode,rec['state'],p,str(seed)]=v
        assert 0<elapsed<=load(DATA/f'end-{seed}.json')['end_ns']-load(DATA/f'host-{seed}.json')['start_ns']
    assert len(cost)==828
    with (DATA/'states.csv').open() as f:
        states = list(csv.DictReader(f))
    assert len(states) == len(cost)
    for r in states:
        assert int(r['accepted_rounds'])==15
        assert int(r['cost_ns'])==cost[r['mode'],r['state'],r['plan'],r['seed']]
    with (DATA/'comparisons.csv').open() as f:
        comparisons=list(csv.DictReader(f))
    assert len(comparisons)==480
    geom=defaultdict(list)
    for q in comparisons:
        m,process=q['mode'],q['process']
        states=groups[q['panel'],q['pipeline']]
        def amount(s,p):
            if process!='overall':
                return cost[m,s,p,process]
            return sorted(cost[m,s,p,str(seed)] for seed in SEEDS)[1]
        a,b=[sum(amount(s,q[k]) for s in states) for k in ['numerator','denominator']]
        assert (int(q['cost_a_ns']),int(q['cost_b_ns']),int(q['saved_ns']))==(a,b,b-a)
        assert float(q['ratio'])==a/b and math.isclose(float(q['saving']),(b-a)/b,abs_tol=1e-13)
        if q['panel']=='main' and process=='overall':
            geom[m,q['numerator'],q['denominator']].append(math.log(a/b))
    with (DATA/'primary.csv').open() as f:
        primary={(r['mode'], r['numerator'], r['denominator']):float(r['geomean_ratio'])
                 for r in csv.DictReader(f)}
    assert set(primary)==set(geom) and len(geom)==24
    for k,v in geom.items():
        assert math.isclose(primary[k],math.exp(sum(v)/3),rel_tol=1e-12)
        assert len(v)==3
        print(*k, 'saving %', round(100*(1-math.exp(sum(v)/3)),3))
    print('Verified 3 logs, all paired timings, 480 reductions, and 5 reconstructed tables.')


if __name__=='__main__':
    audit()
