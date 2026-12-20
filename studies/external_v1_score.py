"""Offline replay of the registered scoring rule. No service calls, no SQL execution."""
import csv
import hashlib
import json
from collections import Counter
from itertools import groupby
from phase5_agent_score import ROOT, RQ1, Reader, classify, read, METRICS

BASE = ROOT / 'local/external_agents_v1_v2'
RAW = BASE / 'data'
REG = ROOT / 'results/studies/external_agents_v1'
DEST = REG.with_name('external_agents_v1_scores')
PAIRS = ROOT / 'output/phase5_review_separate_20261219/audit/paired_detail.csv'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(rec, job, seen):
    assert rec['task'] == job
    tr = rec['trace']
    assert all(tr[k] == job[k] for k in ('slot','model','arm'))
    assert tr['seed'] == int(job['seed'])
    steps = tr['steps']
    assert 1 <= len(steps) == len(rec['turns']) <= 9
    assert sum(s.get('paid',0) for s in steps) == tr['paid'] <= 8
    assert sum(s['model']['usage']['completion_tokens'] for s in steps) == tr['generated'] <= 32768
    for i,(turn,step) in enumerate(zip(rec['turns'],steps)):
        name = 'external-v1-{slot}-{arm}-{model}-{seed}-'.format(**job)+str(i)
        key = hashlib.sha256(name.encode()).hexdigest()
        assert key not in seen
        seen.add(key)
        p = RAW/'studies/replies'/key
        assert p.with_suffix('.started').is_file() and read(p) == step['model']
        assert turn['address'] == step['model']['address']
    return tr


def pair(t):
    return tuple(t[k] for k in ('panel','model','state','seed'))


def tabulate(items):
    dims = ('panel','model','arm')
    def by(r):
        return tuple(r[k] for k in dims)
    result = []
    for key, grp in groupby(sorted(items,key=by),by):
        g = list(grp)
        assert len(g) == (27 if key[0]=='main' else 42)
        row = dict(zip(dims,key))
        row['n'] = len(g)
        for m in METRICS:
            for bound in ('lower','upper'):
                field = bound+'_'+m
                row[field] = sum(x[field] for x in g)
        for field in ('B_Y','C_Y','model_calls','tools','paid','errors','truncated','generated','setup'):
            row[field] = sum(int(x[field]) for x in g)
        row['stops'] = json.dumps(Counter(x['stop'] for x in g),sort_keys=True)
        result.append(row)
    return result


def save(name, items):
    with (DEST/name).open('w',newline='') as f:
        w = csv.DictWriter(f,fieldnames=list(items[0]))
        w.writeheader()
        w.writerows(items)


def main():
    if not __debug__:
        raise RuntimeError('Score with assertions enabled')
    for line in (REG/'SHA256SUMS').read_text().splitlines():
        expected, rel = line.split(None, 1)
        assert digest(ROOT/rel) == expected
        if (RAW/rel).exists():
            assert digest(RAW/rel) == expected
    manifest, = (RAW/'logs').glob('checksums-*')
    files = {str(p.relative_to(RAW)) for d in ('smoke','collection') for p in (RAW/d).glob('*.json')}
    for line in manifest.read_text().splitlines():
        expected, rel = line.split(None, 1)
        files.remove(rel)
        assert digest(RAW/rel) == expected
    assert not files
    assert (BASE/'run-20261219T073315.exit').read_text().strip() == '0'
    audit_path = BASE/'routes/final.json'
    routes = read(audit_path)
    assert routes['preserved'] and routes['original_claim_overlap']==0
    assert sum(routes['done'].values()) == 276
    registry = ROOT/'local/phase5_agent/registry.json'
    visible = read(registry)
    inputs = [REG/'tasks.json',PAIRS,RQ1/'prompts.json',ROOT/'results/studies/t810/checks.json',
              ROOT/'studies/phase5_agent_score.py',ROOT/'studies/phase5_agent_lineage.py',
              ROOT/'studies/external_v1_score.py', ROOT/'studies/t893c_score.py', registry, audit_path, manifest, REG/'SHA256SUMS']
    for name in ('run-20261219T073315.tar.gz','qwen-routes.tar.gz'):
        assert digest(BASE/name) == (BASE/(name+'.sha256')).read_text().split()[0]
        inputs.append(BASE/name)
    jobs = read(inputs[0])
    with PAIRS.open(encoding='utf-8-sig') as f:
        orig = {pair(r):r for r in csv.DictReader(f)}
    assert len(orig)==138 and len(jobs)==276
    assert {(pair(t),t['arm']) for t in jobs} == {(k,a) for k in orig for a in ('spider_lite','thucy')}
    assert {p.stem for p in (RAW/'collection').glob('*.json')} == {t['slot'] for t in jobs}
    prompts = read(inputs[2])
    truth = read(inputs[3])['states']
    seen, items, readers, pending = set(), [], {}, {}
    for t in jobs:
        slot, q = t['slot'], t['request']
        tr = check(read(RAW/'collection'/(slot+'.json')),t,seen)
        assert tr['input_sha256']==visible[t['state']]['visible']
        assert all(x['meter']['evidence']==1 for x in tr['steps'] if 'id' in x)
        if q not in readers:
            info = json.loads(prompts[q]['messages'][1]['content'].splitlines()[-1])
            readers[q] = Reader(dict(text=info['report_sql'],roster=info['upstream'],
                                     keys=info['business_key']),info['tables'])
        trial = classify(tr,truth[t['state']],readers[q])
        row = {k:v for k,v in t.items() if k not in ('gpu','lane')}
        row.update(trial['metrics'],stop=tr['stop'],pending=' '.join(trial['pending']))
        row['first_sql_turn'] = next((i for i,x in enumerate(tr['steps'],1) if 'id' in x),None)
        for b in ('lower','upper'):
            for m in METRICS:
                row[b+'_'+m] = int(trial[b][m])
        for a in ('B','C'):
            for m in ('slot',*METRICS):
                row[a+'_'+m] = orig[pair(t)][a+'_'+m]
        items.append(row)
        if trial['pending']:
            pending[slot] = trial['pending']
    calls = len(seen)
    assert calls == routes['validated_turns']
    smoke = list((RAW/'smoke').glob('*.json'))
    assert len(smoke)==6
    for f in smoke:
        rec = read(f)
        assert rec['task']['panel']=='smoke'
        check(rec,rec['task'],seen)
    assert len(seen)==routes['total_turns_with_smoke']
    assert {f.name for f in (RAW/'studies/replies').iterdir()}==seen|{k+'.started' for k in seen}
    summary = tabulate(items)
    assert len(summary)==8
    DEST.mkdir(exist_ok=True)
    save('paired.csv',items)
    save('summary.csv',summary)
    audit = dict(trials=len(items),calls=calls,routes=routes,pending=pending,
                 inputs={str(p.relative_to(ROOT)):digest(p) for p in inputs})
    (DEST/'audit.json').write_text(json.dumps(audit,indent=2,sort_keys=True)+'\n')
    (DEST/'SHA256SUMS').write_text(''.join(digest(DEST/f)+'  '+f+'\n'
                                            for f in ('paired.csv','summary.csv','audit.json')))
    print(len(items),'registered trials,',calls,'responses,',len(pending),'traces with unresolved fields')


if __name__ == '__main__':
    main()
