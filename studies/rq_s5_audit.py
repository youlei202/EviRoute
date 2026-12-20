"""S5. Offline cross-check of the archived inputs. Does not open a database or run a model."""
import argparse
import csv
import hashlib
import io
import json
import math
from collections import Counter
from pathlib import Path

import sqlglot
from sqlglot import exp
from rq_s3_fusion import normalize_row, parse, render, source

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT/'results/studies'
REVIEW = ROOT/'output/phase5_review_separate_20261219'
S1, S2, S3, S4, S41, OUT = [BASE/f'rq_supplement_v1_s{i}' for i in (1,2,3,4,41,5)]
TIMING = S41/'timing'


def rows(path):
    with path.open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def read(path):
    return json.loads(path.read_bytes())


def check_manifest(folder, parent=ROOT):
    for line in (folder/'SHA256SUMS').read_text().splitlines():
        sig, name = line.split('  ',1)
        assert hashlib.sha256((parent/name).read_bytes()).hexdigest() == sig, name


def emit(name, records, create):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, list(records[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(records)
    path = OUT/name
    if create:
        with path.open('xb') as f:
            f.write(buf.getvalue().encode())
    assert path.read_bytes() == buf.getvalue().encode(), name


def group_from_row(item):
    # Derive the grouped version of the archived Row scaffold before comparing Group.
    state = item['state']
    plans = read(TIMING/(state+'.plans.json'))
    row = plans['row']['sql']
    assert row == read(BASE/'phase5_rq2'/(state+'.plans.json'))['row']['sql']
    assert normalize_row(row) == {k:v for k,v in read(S3/'cores.json')[state].items() if k!='modes'}
    q = parse(row)
    body = q.args['with_'].expressions[-1].this
    projection = source(body).this
    cols = projection.expressions[:-1]
    probes = [e.unalias().name for e in cols]
    used = {c.name for j in body.args['joins'] for c in j.args['on'].find_all(exp.Column)
            if c.table == 'a'}
    assert {c.alias for c in cols} == used
    assert render(projection.expressions[-1]) == '1 AS copies' and not projection.args.get('group')
    projection.set('expressions', [*cols, exp.alias_(exp.Count(this=exp.Star()),'copies')])
    projection.set('group', exp.Group(all=True))
    target = parse(plans['group']['sql'])
    assert render(q) == render(target), state
    info = read(TIMING/'verified.json')[state]
    assert probes == info['probes']
    return dict(state=state, panel=item['panel'], pipeline=item['pipeline'], request=item['request'],
                probes='+'.join(probes), N=info['rows'], G=info['groups'],
                fused_preagg_matches_row=True, weighted_grouping_matches_group=True)


def counts():
    lookup = {r['request']:r['panel'] for r in rows(S1/'requests.csv')}
    assert len(lookup)==15
    summary = {name:Counter() for name in ('main','sensitivity','mechanism')}
    switches = []
    for line in (S2/'checks.jsonl').read_text().splitlines():
        r = json.loads(line)
        panel = lookup[r['request']]
        c = summary[panel]
        c['bindings'] += 1
        oracle = r['oracle']
        for plan in ('shared_outer','shared_cte'):
            test = r['reports'][plan]
            assert test['ok'] and test['keys']['ok'] and test['receipt']==oracle
            assert test['keys']['comparisons']==r['n']*len(oracle)
        c['versions'] += len(oracle)
        c['key_versions_per_plan'] += r['n']*len(oracle)
        m,e = oracle['current']['after']
        alternatives = [v['after'] for k,v in oracle.items() if k!='current']
        c['switches'] += len(alternatives)
        c['bindings_M_changes'] += any(a!=m for a,b in alternatives)
        c['bindings_E_changes'] += any(b!=e for a,b in alternatives)
        c['switches_restore_and_add_excess'] += sum(a<m and b>e for a,b in alternatives)
        c['switches_reduce_excess'] += sum(b<e for a,b in alternatives)
        c['bindings_disposition_guess_wrong'] += int(m>0 and e==0 and [0,0] not in alternatives)
        if panel!='mechanism':
            switches.append(dict(panel=panel,request=r['request'],state=r['state'],M=m,E=e,
                candidates=len(alternatives),changed_M=sum(a!=m for a,b in alternatives),
                changed_E=sum(b!=e for a,b in alternatives),
                outcome='keep' if not (m or e) else ('switch' if [0,0] in alternatives else 'none')))
    assert len(switches)==23
    for x in rows(S2/'summary.csv'):
        c = summary[x['panel']]
        for k in ('bindings','versions','key_versions'):
            assert int(x[k])==c[k if k!='key_versions' else 'key_versions_per_plan']
    return [dict(panel=k,**v) for k,v in summary.items()], switches


def first():
    result=[]
    pairs=rows(S1/'pairs.csv')
    for r in rows(S1/'requests.csv'):
        assert r['passed']=='True' and r['checked_versions']==r['same_as_row']
        d={k:r[k] for k in ('panel','request','bindings','checked_versions')}
        d.update(mutation_replay='pass',row='pass')
        part=[x for x in pairs if x['request']==r['request']]
        assert len(part)==7 and all(x['outcome'] in ('both','replay_only') for x in part)
        for model in ('Qwen3.6-27B','gpt-oss-120b'):
            for seed in ('11','23','47'):
                p,=[x for x in part if x['comparator']==model and x['seed']==seed]
                d[model+'_'+seed]='pass' if p['outcome']=='both' else p['other_flags']
        result.append(d)
    return result


def comparison():
    out=[]
    for label,folder in [('S4',S4),('S4.1',TIMING)]:
        table=rows(folder/'comparisons.csv')
        assert not rows(folder/'failures.csv')
        for q in rows(folder/'primary.csv'):
            items=[r for r in table if r['panel']=='main' and r['process']=='overall'
                   and all(r[k]==q[k] for k in ('mode','numerator','denominator'))]
            by={r['pipeline']:int(r['cost_a_ns'])/int(r['cost_b_ns']) for r in items}
            assert len(items)==len(by)==3
            geo=math.prod(by.values())**(1/3)
            assert math.isclose(geo,float(q['geomean_ratio']),rel_tol=1e-12)
            assert math.isclose(1-geo,float(q['saving']),abs_tol=1e-12)
            out.append(dict(batch=label,**q,**{k+'_ratio':v for k,v in by.items()}))
    return out


def reviewed():
    pairs=rows(REVIEW/'audit/paired_detail.csv')
    assert len(pairs)==138
    out=[]
    for name in ('Qwen3.6-27B','gpt-oss-120b'):
        part=[r for r in pairs if r['panel']=='main' and r['model']==name]
        assert len(part)==27
        wins=[r for r in part if r['C_Y']=='1' and r['B_Y']=='0']
        out.append(dict(model=name,pairs=len(part),
            **{k:sum(int(r[k]) for r in part) for k in ('B_F','C_F','B_Y','C_Y')},
            C_only_Y=len(wins),both_F_C_only_Y=sum(r['B_F']==r['C_F']=='1' for r in wins)))
    return out


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--create',action='store_true')
    args=parser.parse_args()
    if not __debug__ or sqlglot.__version__!='30.40.0':
        raise SystemExit('Use SQLGlot 30.40.0 with assertions enabled')
    for d in (BASE/'phase5_design',BASE/'phase5_rq2',BASE/'rq_supplement_v1',S1,S2,S3,S4,S41):
        check_manifest(d)
    check_manifest(REVIEW,REVIEW)
    summaries, switches=counts()
    for name,table in [('rq1.csv',first()),('coverage.csv',summaries),('effects.csv',switches),
                       ('group.csv',[group_from_row(i) for i in rows(BASE/'phase5_design/inputs.csv')]),
                       ('timing.csv',comparison()),('agent.csv',reviewed())]:
        emit(name,table,args.create)
        print(name,len(table))
