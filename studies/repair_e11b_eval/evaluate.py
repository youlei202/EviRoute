"""Gold-side evaluation for the frozen E11 follow-up. No model or SQL calls.

Input paths are already committed decisions; only evaluation can see the
reference and per-result containment flags. FEQ is reconstructed independently.
"""
import argparse
from collections import Counter, defaultdict
from functools import lru_cache
import csv
import gzip
import hashlib
import json
from pathlib import Path
import random

HERE = Path(__file__).resolve().parent
SEED = 20261227
B = 4000
ARMS = ('raw', 'old', 'new', 'masked')
SUBSETS = ('all', 'missing', 'missing_any_success', 'missing_all_success',
           'missing_no_timeout', 'missing_also_set', 'strict_wrong', 'missing_rank', 'missing_nonrank',
           'covered', 'projection_only', 'rank', 'nonrank', 'rank_unknown',
           'verified', 'nonempty', 'requested_probe')
PAIRS = (('raw', 'old'), ('raw', 'new'), ('old', 'new'), ('masked', 'new'),
         ('old', 'masked'))


def digest(path):
    with path.open('rb') as fp:
        return hashlib.file_digest(fp, 'sha256').hexdigest()


def read(path):
    opener = gzip.open if path.suffix=='.gz' else open
    with opener(path, 'rt') as fp:
        yield from map(json.loads, fp)


def save(path, records):
    with path.open('w', newline='') as fp:
        if records:
            w = csv.DictWriter(fp, fieldnames=records[0], lineterminator='\n')
            w.writeheader()
            w.writerows(records)


def bind_protocol():
    for line in (HERE/'protocol.sha256').read_text().splitlines():
        sha, name = line.split()
        assert digest(HERE/Path(name).name) == sha, name


def rate(k, n):
    return round(100*k/n, 6) if n else None


def pct(values, p):
    if not values:
        return None
    y = sorted(values)
    q = p*(len(y)-1)
    i = int(q)
    return round(y[i] + (q-i)*(y[min(i+1, len(y)-1)]-y[i]), 6)


@lru_cache(maxsize=24)
def resamples(k):
    rng = random.Random(SEED)
    return [rng.choices(range(k), k=k) for _ in range(B)]


@lru_cache(maxsize=1024)
def intervals(stats):
    """E11 paired database cluster percentile interval, for represented DBs."""
    if len(stats) < 2:
        return None, None
    sizes, deltas = zip(*stats)
    boot = [100*sum(map(deltas.__getitem__, j))/sum(map(sizes.__getitem__, j))
            for j in resamples(len(stats))]
    return pct(boot, .025), pct(boot, .975)


def check_observation(x, ref):
    """Enforce consequences of typed result equality before any aggregation."""
    ok = x['label'] is not None
    assert ok == (x['failure'] is None)
    if ok:
        assert 0 <= x['rows'] <= 10000 and x['cols'] > 0
    assert x['contains'] in (True, False) and x['set_equal'] in (True, False)
    exact = bool(ok and x['label'] == ref['label'])
    if exact:
        assert x['contains'] and x['set_equal']
    if not ok or ref['label'] is None:
        assert not x['contains'] and not x['set_equal']
    if x['contains']:
        assert ref['rows'] == x['rows']
        if x['rows']:
            assert x['cols'] >= ref['cols']
            assert exact == (x['cols'] == ref['cols'])
    if x['set_equal'] and x['rows']:
        assert ref['rows'] and x['cols'] == ref['cols']


def pool(arm, r, ref):
    obs = r['observed']
    qs = list(dict.fromkeys(r['queries']))
    assert len(qs) == len(obs)
    assert all(q.strip() for q in qs)
    for x in obs:
        check_observation(x, ref)
    probe = r['probe'] or {}
    assert not (arm == 'raw' and probe)
    if probe:
        assert probe['sql']
    assert len(qs)+int(bool(probe)) <= 4
    ys = [o['label'] for o in obs if o['label'] is not None]
    success = len(ys)
    out = dict(unique=len(obs), valid=success,
               all_success=int(success > 0 and success == len(obs)),
               timed_out=int(any(x['failure'] == 'timeout' for x in obs)),
               agreed=int(success >= 2 and success == len(obs) and len(set(ys)) == 1),
               exact_pool=int(ref['label'] is not None and ref['label'] in ys),
               contains_pool=int(any(x['contains'] for x in obs)),
               set_pool=int(any(x['set_equal'] for x in obs)))
    return out


def feq(arm, r, ref):
    meta = pool(arm, r, ref)
    obs, probe = r['observed'], r['probe'] or {}
    ix = next((j for j, v in enumerate(obs) if v['label'] is not None), None)
    take = obs[ix] if ix is not None else None
    cost = len(obs) if ix is None else ix+1
    original = list(dict.fromkeys(r['queries']))
    choice = r['queries'].index(original[ix]) if ix is not None else None
    prefix = obs[:cost]
    physical = prefix.copy()
    for event in r.get('drift', []):
        j = event['index']
        assert 0 <= j < cost
        physical[j] = event['actual']
    dec = r['decisions']['FEQ']
    assert dec['co'] == ([] if choice is None else [choice])
    assert dec['paid'] == cost + int(bool(probe)) <= 4
    exact = int(take is not None and take['label']==ref['label'])
    verified = int(ref['label'] is not None)
    status = ('A' if take is None else 'U' if not verified else 'C' if exact else 'W')
    ordered = int(bool(exact and ref.get('order') is not None and take.get('order')==ref['order']))
    ns = dec.get('ns')
    return dict(**meta, arm=arm, status=status, correct=exact, wrong=int(status=='W'),
                abstain=int(status=='A'), unverifiable_return=int(status=='U'),
                contains=int(bool(take and take['contains'])),
                set_equal=int(bool(take and take['set_equal'])), ordered=ordered,
                choice=choice, selected_label=take['label'] if take else None,
                sql=dec['paid'], probe=int(bool(probe)),
                probe_failed=int(bool(probe.get('failed'))),
                drift_events=len(r.get('drift',[])),
                failures=sum(o['failure'] is not None for o in physical)+int(bool(probe.get('failed'))),
                rows=sum(o['rows'] for o in physical)+probe.get('fetched',probe.get('rows',0)),
                ticks=sum(o['ticks'] for o in physical)+probe.get('ticks',0),
                asks=0, ms=None if ns is None else ns/1e6)


def classify(raw, new, ref):
    rank = ref['rank']
    assert rank in (False, True, None)
    verified = ref['label'] is not None
    nonempty = verified and ref['rows'] > 0
    covered = nonempty and raw['contains_pool']
    missing = nonempty and not covered
    return dict(all=True, missing=missing,
                missing_any_success=missing and raw['valid'] > 0,
                missing_all_success=missing and raw['all_success'],
                missing_no_timeout=missing and not raw['timed_out'],
                missing_also_set=missing and not raw['set_pool'],
                strict_wrong=missing and raw['agreed'],
                missing_rank=missing and rank == 1,
                missing_nonrank=missing and rank == 0,
                covered=bool(covered),
                projection_only=covered and not raw['exact_pool'],
                rank=rank == 1, nonrank=rank == 0, rank_unknown=rank is None,
                verified=verified, nonempty=nonempty, requested_probe=new['probe'])


def cases(model, refs, path, arms):
    groups = defaultdict(dict)
    for r in read(path):
        i, arm = r['id'], r['arm']
        assert i in refs and model==r['model'] and refs[i]['db']==r['db']
        assert arm in arms and arm not in groups[i]
        groups[i][arm] = r
    assert groups.keys()==refs.keys(), 'incomplete request panel'
    output, audit = [], []
    for i, ref in refs.items():
        g = groups[i]
        assert set(g)==set(arms)
        d = {k:feq(k,g[k],ref) for k in arms}
        if 'masked' in g:
            a = g['new']['probe'] or {}
            b = g['masked']['probe'] or {}
            assert a.get('sql') == b.get('sql'), 'masked probe changed'
            if not a:
                assert g['new']['queries']==g['masked']['queries'], 'unprobed paths differ'
        flags = classify(d['raw'], d['new'], ref)
        assert tuple(flags)==SUBSETS
        if flags['missing']:
            assert not d['raw']['contains'] and not d['raw']['correct']
        assert flags['missing']+flags['covered']==flags['nonempty']
        # A timeout can differ across physical runs. Preserve each measured path.
        repeated = defaultdict(set)
        for k,r in g.items():
            for sql,x in zip(dict.fromkeys(r['queries']),r['observed'],strict=True):
                repeated[sql].add((x['label'],x['failure'],x['contains'],x['set_equal']))
        drift = sum(len(v)>1 for v in repeated.values())
        trial = dict(model=model, id=i, db=ref['db'], ref_failure=ref['failure'],
                     ref_rows=ref['rows'], ref_cols=ref['cols'],
                     **{k:int(v) for k,v in flags.items()}, repeated_sql_drift=drift,
                     any_physical_drift=int(any(v['drift_events'] for v in d.values())))
        audit.append(dict(**trial,
            raw_n=d['raw']['unique'], raw_valid=d['raw']['valid'],
            raw_exact=d['raw']['exact_pool'], raw_contains=d['raw']['contains_pool'],
            raw_set=d['raw']['set_pool'],
            raw_agreed=d['raw']['agreed'],
            probe_drift=int((a.get('failed'),a.get('digest'))!=(b.get('failed'),b.get('digest'))) if 'masked' in g else None,
            list_change_vs_mask=int(g['new']['queries']!=g['masked']['queries']) if 'masked' in g else None,
            result_change_vs_mask=int(d['new']['selected_label']!=d['masked']['selected_label']) if 'masked' in g else None))
        output.append(dict(meta=trial, data=d))
    return output, audit


def summary(pairs, arm):
    group = [p['data'][arm] for p in pairs]
    n = len(group)
    counts = {k:sum(r[k] for r in group) for k in
              ('correct','wrong','abstain','unverifiable_return','contains','ordered','set_equal',
               'exact_pool','contains_pool','set_pool','sql','probe','probe_failed','failures','rows','ticks','asks','drift_events')}
    assert n == sum(counts[k] for k in ('correct','wrong','abstain','unverifiable_return'))
    ts = [r['ms'] for r in group if r['ms'] is not None]
    return dict(arm=arm,n=n,dbs=len({r['meta']['db'] for r in pairs}),**counts,
                accuracy=rate(counts['correct'],n), containment=rate(counts['contains'],n),
                set_equal_pct=rate(counts['set_equal'],n), avg_sql=round(counts['sql']/n,6) if n else None,
                max_sql=max((r['sql'] for r in group),default=None),
                timed=len(ts), p50_ms=pct(ts,.50) if n==len(ts) else None,
                p95_ms=pct(ts,.95) if n==len(ts) else None)


def contrast(pairs, base, test):
    by_db = defaultdict(list)
    table = Counter()
    before = after = c_gain = c_loss = set_gain = set_loss = 0
    missing_gain = selected_contained_gain = changes = 0
    for p in pairs:
        a, b = p['data'][base], p['data'][test]
        by_db[p['meta']['db']].append(b['correct']-a['correct'])
        table[a['status']+b['status']]+=1
        before+=a['correct']
        after+=b['correct']
        c_gain+=b['contains']>a['contains']
        c_loss+=b['contains']<a['contains']
        set_gain+=b['set_equal']>a['set_equal']
        set_loss+=b['set_equal']<a['set_equal']
        changes+=a['selected_label']!=b['selected_label']
        if b['correct']>a['correct']:
            missing_gain+=p['meta']['missing']
            selected_contained_gain+=a['contains']
    stats = tuple((len(by_db[db]),sum(by_db[db])) for db in sorted(by_db))
    lo, hi = intervals(stats)
    n = len(pairs)
    gain, loss = table['AC']+table['WC'], table['CA']+table['CW']
    assert before+gain-loss==after
    return dict(base=base,test=test,n=n,dbs=len(stats),before=before,after=after,
                gain=gain,loss=loss,net=gain-loss,pp=rate(gain-loss,n),lo=lo,hi=hi,
                won=sum(d>0 for _,d in stats),lost=sum(d<0 for _,d in stats),
                missing_gain=missing_gain,selected_contained_gain=selected_contained_gain,
                contains_gain=c_gain,contains_loss=c_loss,contains_pp=rate(c_gain-c_loss,n),
                set_gain=set_gain,set_loss=set_loss,set_pp=rate(set_gain-set_loss,n),
                changed_answer=changes,**{a+b:table[a+b] for a in 'CWAU' for b in 'CWAU'})


def evaluate(source, out, models, arms, expected=None):
    bind_protocol()
    path = source/'references.jsonl.gz'
    inputs = [path]
    refs = {}
    for ref in read(path):
        i = ref['id']
        assert i not in refs and ref['db']
        assert (ref['failure'] is None)==(ref['label'] is not None)
        if ref['label'] is not None:
            assert ref['cols']>0 and 0<=ref['rows']<=10000
        refs[i] = ref
    assert len(refs)>0 and (expected is None or len(refs)==expected)
    if expected is not None:
        assert sorted(refs)==list(range(expected)), 'missing original request identifiers'
    dbs = sorted({r['db'] for r in refs.values()})
    assert len(set(arms))==len(arms) and {'raw','new'} <= set(arms) <= set(ARMS)
    assert len(set(models))==len(models)
    summaries, contrasts, database, loo, records, panel = [], [], [], [], [], []
    for model in models:
        src = source/f'live_{model}.jsonl.gz'
        inputs.append(src)
        pairs, flags = cases(model, refs, src, arms)
        panel.extend(flags)
        records.extend(dict(**p['meta'], **p['data'][a]) for p in pairs for a in arms)
        for subset in SUBSETS:
            rows = [p for p in pairs if p['meta'][subset]]
            for a in arms:
                summaries.append(dict(model=model,subset=subset,**summary(rows,a)))
            for base,test in PAIRS:
                if base not in arms or test not in arms:
                    continue
                contrast_row = contrast(rows,base,test)
                contrasts.append(dict(model=model,subset=subset,**contrast_row))
                if subset in ('all','missing') and contrast_row['n']:
                    print(model,subset,base,test,*[contrast_row[k] for k in ('n','before','after','gain','loss','pp','lo','hi')])
            if subset in ('all','missing','strict_wrong'):
                for db in dbs:
                    group = [p for p in rows if p['meta']['db']==db]
                    for a in arms:
                        database.append(dict(model=model,subset=subset,db=db,**summary(group,a)))
                    if subset=='strict_wrong':
                        continue
                    left = [p for p in rows if p['meta']['db']!=db]
                    for base,test in PAIRS:
                        if base in arms and test in arms:
                            loo.append(dict(model=model,subset=subset,omitted=db,**contrast(left,base,test)))
    out.mkdir(exist_ok=True,parents=True)
    for name,data in [('summary', summaries), ('contrasts',contrasts), ('bydb',database),
                      ('leave_one_out',loo), ('records',records), ('panel',panel)]:
        save(out/(name+'.csv'), data)
    metadata = dict(bootstrap=B,seed=SEED,n=len(refs),models=list(models),arms=list(arms),dbs=dbs,
                    inputs={p.name:digest(p) for p in inputs},protocol_sha=digest(HERE/'protocol.sha256'))
    (out/'run.json').write_text(json.dumps(metadata,indent=2,sort_keys=True)+'\n')


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--source',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--models',nargs='+',default=['8B','32B'])
    p.add_argument('--arms',nargs='+',default=list(ARMS),choices=ARMS)
    p.add_argument('--expected',type=int)
    evaluate(**vars(p.parse_args()))
