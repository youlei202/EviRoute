"""Offline reduction of the S4.1 supplement using the phase5.1-v1 reduction, no timing or database access."""
import csv
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import prod
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'results/studies'
DESIGN = BASE / 'phase5_design'
SUPPLEMENT = BASE / 'rq_supplement_v1_s41/registration'
DATA = SUPPLEMENT.parent / 'timing'
PLANS = ['replay','preagg','row','shared_cte','shared_outer','group']
PAIRS = [('group','shared_cte'), ('group','shared_outer'), ('group','row'),
         ('group','preagg'), ('group','replay'), ('row','replay'),
         ('row','shared_cte'), ('row','shared_outer'), ('shared_outer','replay'),
         ('row','preagg'), ('preagg','replay'), ('shared_cte','preagg')]
SEEDS = (11,23,47)
PANELS = {'main':['retail','sites','beans'], 'sensitivity':['retail','sites']}
TITLES = {'main':'主比较', 'sensitivity':'受控扰动', 'retail':'零售发票','sites':'站点','beans':'订单'}
MODES = ('with_cert','without_cert')


def load(p):
    return json.loads(p.read_bytes())


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def read_csv(name):
    with ((SUPPLEMENT if name=='timing.csv' else DESIGN)/name).open() as f:
        return list(csv.DictReader(f))


def validate():
    if not __debug__:
        raise ValueError('run without -O')
    env=load(DATA/'environment.json')
    assert env['plans']==PLANS and env['database']=='1.4.3' and env['sqlglot']=='30.40.0'
    assert env['runner']==sha(ROOT/'studies/rq_s41_run.py')
    assert env['harness']==sha(ROOT/'studies/phase5_rq2_run.py')
    assert env['timing']==sha(SUPPLEMENT/'timing.csv')
    assert env['registry']==sha(DESIGN/'SHA256SUMS')
    assert env['supplement']==sha(SUPPLEMENT/'SHA256SUMS')
    for name,sig in env['provenance']['sources'].items():
        assert sha(ROOT/'studies'/(name+'.py'))==sig
    lock=load(DATA/'lock.json')
    assert len(lock)==25
    for name,sig in lock.items():
        assert sha(DATA/name)==sig
    for row in (SUPPLEMENT/'SHA256SUMS').read_text().splitlines():
        sig, name = row.split('  ',1)
        assert sha(ROOT/name)==sig, name
    checks=load(DATA/'verified.json')
    inputs=read_csv('inputs.csv')
    expected=load(BASE/'phase5_rq2/verified.json')
    assert len(checks)==len(inputs)==23
    for item in inputs:
        state=item['state']
        check=checks[state]
        assert all(check[k]==expected[state][k] for k in ('snapshot','rows','receipt','receipt_sha256'))
        assert 0 < check['groups'] <= check['rows']
        assert expected[state]['keyed_equal']['group'] == expected[state]['counts_verified']
        assert sha256(json.dumps(check['receipt'], sort_keys=True, separators=(',', ':')).encode()).hexdigest()==check['receipt_sha256']
        path=DATA/(state+'.plans.json')
        assert sha(path)==check['explain_sha256']
        plans=load(path)
        paired=load(BASE/'rq_supplement_v1_s2/plans'/(item['request']+'-'+state+'.json'))
        for plan in PLANS:
            sql=plans[plan]['sql']
            if plan.startswith('shared_'):
                assert sql==paired['generated'][plan]['sql']
            else:
                assert sha256(sql.encode()).hexdigest()==expected[state]['sql_sha256'][plan]
            assert plans[plan]['physical']
    schedule=read_csv('timing.csv')
    assert len(schedule)==len({r['block'] for r in schedule})==1173
    times=defaultdict(list)
    certs={}
    counts=Counter()
    failures=[]
    pids=set()
    previous=0
    for seed in SEEDS:
        host=load(DATA/f'host-{seed}.json')
        end=load(DATA/f'end-{seed}.json')
        assert host['start_ns']>=previous and end['end_ns']>host['start_ns']
        previous=end['end_ns']
        assert host['pid'] not in pids
        pids.add(host['pid'])
        assert host['config']['threads']==1 and host['clock']['monotonic']
        for field in env.keys()-{'pid','start_ns','command','load','power'}:
            assert host[field]==env[field]
        path=DATA/f'run-{seed}.jsonl'
        assert sha(path)==end['log']
        logs=[json.loads(t) for t in path.read_text().splitlines()]
        assert [z['state'] for z in logs]==[r['state'] for r in inputs]
        for row in logs:
            state=row['state']
            assert row['seed']==seed and row['cert_ns']>0 and row['n']==checks[state]['rows']
            certs[state,seed]=row['cert_ns']
            subset=[b for b in schedule if b['state']==state and int(b['process_seed'])==seed]
            assert len(subset)==17
            for b,c in zip(subset,row['blocks'],strict=True):
                assert c['id']==b['block']
                assert [e['plan'] for e in c['events']]==[b[k] for k in ('first','second','third','fourth','fifth','sixth')]
                for e in c['events']:
                    plan=e['plan']
                    counts[b['panel'],b['phase']]+=1
                    if not e['ok']:
                        failures.append((seed,state,b['block'],plan))
                    else:
                        assert e['elapsed_ns']>0 and e['receipt_sha256']==checks[state]['receipt_sha256']
                        if b['phase']=='measured':
                            times[state,seed,plan].append(e['elapsed_ns'])
    assert counts=={('main','measured'):2430,('sensitivity','measured'):3780,
                    ('main','warmup'):324,('sensitivity','warmup'):504}
    return inputs,times,certs,failures


def save_csv(path,cols,records):
    with path.open('x') as f:
        w=csv.writer(f,lineterminator='\n')
        w.writerow(cols)
        w.writerows(records)


def summarize(out):
    inputs,times,certs,failures=validate()
    invalid={(s,p) for _,s,_,p in failures}
    state_rows=[]
    by_state={}
    totals={}
    comparisons=[]
    geom={}
    ratios={}
    for mode in MODES:
        for r in inputs:
            state=r['state']
            for plan in PLANS:
                medians=[]
                for seed in SEEDS:
                    t=times[state,seed,plan]
                    valid=len(t)==15 and (state,plan) not in invalid
                    cert=certs[state,seed]
                    value=median(t)+(cert if mode=='with_cert' else 0) if valid else None
                    medians.append(value)
                    by_state[mode,state,plan,seed]=value
                    state_rows.append([mode,r['panel'],r['pipeline'],state,plan,seed,cert,len(t),value])
                by_state[mode,state,plan,'overall']=median(medians) if None not in medians else None
        for panel,pipes in PANELS.items():
            for pipe in pipes:
                states=[r['state'] for r in inputs if (r['panel'],r['pipeline'])==(panel,pipe)]
                for process in (*SEEDS,'overall'):
                    total={}
                    for plan in PLANS:
                        values=[by_state[mode,s,plan,process] for s in states]
                        total[plan]=sum(values) if None not in values else None
                    totals[mode,panel,pipe,process]=total
                    for a,b in PAIRS:
                        x,y=total[a],total[b]
                        ok=x is not None and y is not None
                        ratio=x/y if ok else None
                        ratios[mode,panel,pipe,process,a,b]=ratio
                        comparisons.append([mode,panel,pipe,len(states),process,a,b,x,y,
                            y-x if ok else None,ratio,1-ratio if ok else None])
        for a,b in PAIRS:
            values=[ratios[mode,'main',pipe,'overall',a,b] for pipe in PANELS['main']]
            geom[mode,a,b]=prod(values)**(1/3) if None not in values else None
    save_csv(out/'states.csv',['mode','panel','pipeline','state','plan','seed','cert_ns',
        'accepted_rounds','cost_ns'],state_rows)
    save_csv(out/'comparisons.csv',['mode','panel','pipeline','states','process','numerator',
        'denominator','cost_a_ns','cost_b_ns','saved_ns','ratio','saving'],comparisons)
    save_csv(out/'failures.csv',['seed','state','block','plan'],failures)
    save_csv(out/'primary.csv',['mode','numerator','denominator','geomean_ratio','saving'],
             [[m,a,b,v,1-v if v is not None else None] for (m,a,b),v in geom.items()])
    lines=['# S4.1　同等证据下的取证成本（毫秒）','',
           '[登记方案](../registration/plan.md) · [逐状态中位数](states.csv) · [逐进程和汇总对比](comparisons.csv) · [回执](verified.json) · [逐键核对](../../rq_supplement_v1_s2/report.md) · [失败清单](failures.csv)','',
           '各状态先取进程内 15 次中位数，主表加一次该进程的名单认证耗时，再取三个进程的中位数，最后按管道求和。毫秒为各状态各核验一次的合计。表中时间比小于 1 表示分子对应的计划更快。','',
           f'按登记顺序检查了 828 次预热和 6,210 次计时。失败记录共 {len(failures)} 条。','']
    def fmt(x,d=3):
        return f'{x:.{d}f}' if x is not None else '不可判'
    def ms(x):
        return fmt(x/1e6,4) if x is not None else '不可判'
    def ratio_text(x):
        return fmt(x,5)
    lines+=['## 主比较的三管道等权几何平均','',
            '| 对比 | 含认证时间比 | 含认证省时率 | 扣除认证时间比 | 扣除认证省时率 |',
            '|---|---:|---:|---:|---:|']
    for a,b in PAIRS:
        fields=[a+'/'+b]
        for mode in MODES:
            v=geom[mode,a,b]
            fields.extend([ratio_text(v), f'{100*(1-v):.2f}%' if v is not None else '不可判'])
        lines.append('| '+' | '.join(fields)+' |')
    lines.append('')
    for mode in MODES:
        lines+=['## '+('含一次名单认证' if mode=='with_cert' else '不含名单认证'),'']
        for panel,pipes in PANELS.items():
            lines+=['### '+TITLES[panel],'',
                    '| 管道 | 状态数 | '+' | '.join(PLANS)+ ' | 失败数 |',
                    '|---|'+'---:|'*(len(PLANS)+2)]
            for pipe in pipes:
                states=[r['state'] for r in inputs if (r['panel'],r['pipeline'])==(panel,pipe)]
                t=totals[mode,panel,pipe,'overall']
                fields=[TITLES[pipe],str(len(states))]+[ms(t[p]) for p in PLANS]
                fields.append(str(sum(s in states for _,s,_,_ in failures)))
                lines.append('| '+' | '.join(fields)+' |')
            lines+=['','正数表示分子计划节省时间，负数表示增加耗时。最后三列给出三个进程各自的耗时比。','',
                    '| 管道 | 对比 | 节省毫秒 | 省时率 | 11 | 23 | 47 |',
                    '|---|---|---:|---:|---:|---:|---:|']
            for pipe in pipes:
                t=totals[mode,panel,pipe,'overall']
                for a,b in PAIRS:
                    ratio=ratios[mode,panel,pipe,'overall',a,b]
                    saved=ms(t[b]-t[a]) if ratio is not None else '不可判'
                    percent=f'{100*(1-ratio):.2f}%' if ratio is not None else '不可判'
                    lines.append(f'| {TITLES[pipe]} | {a}/{b} | {saved} | {percent} | '+' | '.join(
                        ratio_text(ratios[mode,panel,pipe,s,a,b]) for s in SEEDS)+' |')
            lines+=['']
    if failures:
        lines+=['## 失败明细','']+['- '+' / '.join(map(str,r)) for r in failures]
    with (out/'tables.md').open('x') as f:
        f.write('\n'.join(lines)+'\n')


if __name__=='__main__':
    summarize(DATA)

