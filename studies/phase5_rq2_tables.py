"""Offline reduction of phase5.1-v1 RQ2 logs, no timing or database access."""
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
DATA = BASE / 'phase5_rq2'
PLANS = ['replay','preagg','row','group']
PAIRS = [('row','preagg'), ('row','replay'), ('group','row'), ('preagg','replay')]
SEEDS = (11,23,47)
PANELS = {'main':['retail','sites','beans'], 'sensitivity':['retail','sites']}
TITLES = {'main':'主比较', 'sensitivity':'受控扰动', 'retail':'零售发票','sites':'站点','beans':'订单'}
MODES = ('with_cert','without_cert')


def load(p):
    return json.loads(p.read_bytes())


def sha(p):
    return sha256(p.read_bytes()).hexdigest()


def read_csv(name):
    with (DESIGN/name).open() as f:
        return list(csv.DictReader(f))


def validate():
    if not __debug__:
        raise ValueError('run without -O')
    spec=load(DESIGN/'protocol.json')
    assert tuple(spec['seeds'])==SEEDS and spec['rq2']['plans']==PLANS
    checks=load(DATA/'verified.json')
    expected=load(BASE/'t810/checks.json')['states']
    inputs=read_csv('inputs.csv')
    refs=load(BASE/'phase5_rq1/reference.json')['states']
    assert len(checks)==len(inputs)==23
    for item in inputs:
        state=item['state']
        check=checks[state]
        assert all(check[k]==v for k,v in expected[state].items() if k!='controlled_input_change')
        encoded=json.dumps(check['receipt'],sort_keys=True,separators=(',',':')).encode()
        assert sha256(encoded).hexdigest()==check['receipt_sha256']
        keys=sorted(check['receipt'],key=lambda k:0 if k=='current' else int(k.split(':')[0]))
        assert [check['receipt'][k]['after'] for k in keys]==refs[item['request']][state]['after']
        assert check['keyed_equal']==dict.fromkeys(PLANS[1:],check['rows']*len(keys))
        path=DATA/(state+'.plans.json')
        assert sha(path)==check['explain_sha256']
        plans=load(path)
        for plan in PLANS:
            assert sha256(plans[plan]['sql'].encode()).hexdigest()==check['sql_sha256'][plan]
            assert plans[plan]['physical']
    schedule=read_csv('timing.csv')
    assert len(schedule)==len({r['block'] for r in schedule})==1173
    env=load(DATA/'environment.json')
    assert env['runner']==sha(ROOT/'studies/phase5_rq2_run.py')
    assert env['timing']==sha(DESIGN/'timing.csv') and env['registry']==sha(DESIGN/'SHA256SUMS')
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
        for field in ['runner','registry','timing','cpu','system','database','sqlglot','python','config']:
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
                assert [e['plan'] for e in c['events']]==[b[k] for k in ('first','second','third','fourth')]
                for e in c['events']:
                    plan=e['plan']
                    counts[b['panel'],b['phase']]+=1
                    if not e['ok']:
                        failures.append((seed,state,b['block'],plan))
                    else:
                        assert e['elapsed_ns']>0 and e['receipt_sha256']==checks[state]['receipt_sha256']
                        if b['phase']=='measured':
                            times[state,seed,plan].append(e['elapsed_ns'])
    assert counts=={('main','measured'):1620,('sensitivity','measured'):2520,
                    ('main','warmup'):216,('sensitivity','warmup'):336}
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
    lines=['# 表 4　同等证据下的取证成本','',
           '[登记方案](../../../studies/phase5_design.md) · [逐状态中位数](states.csv) · [逐进程和汇总对比](comparisons.csv) · [逐键核对](verified.json)','',
           '各状态先取进程内 15 次中位数，主表加一次该进程的名单认证耗时，再取三个进程的中位数，最后按管道求和。毫秒为各状态各核验一次的合计。表中时间比小于 1 表示分子对应的计划更快。','',
           f'按登记顺序检查了 552 次预热和 4,140 次计时。失败记录共 {len(failures)} 条。','']
    def fmt(x,d=3):
        return f'{x:.{d}f}' if x is not None else '不可判'
    def ms(x):
        return fmt(x/1e6,4) if x is not None else '不可判'
    def ratio_text(x):
        return fmt(x,5)
    for mode in MODES:
        lines+=['## '+('含一次名单认证' if mode=='with_cert' else '不含名单认证'),'']
        for panel,pipes in PANELS.items():
            lines+=['### '+TITLES[panel],'',
                    '| 管道 | 状态数 | replay | preagg | row | group | row/preagg | row/replay | group/row | preagg/replay | 不等价或缺测 |',
                    '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
            for pipe in pipes:
                states=[r['state'] for r in inputs if (r['panel'],r['pipeline'])==(panel,pipe)]
                t=totals[mode,panel,pipe,'overall']
                lines.append('| '+' | '.join([TITLES[pipe],str(len(states))]+[ms(t[p]) for p in PLANS]+[
                    ratio_text(ratios[mode,panel,pipe,'overall',a,b]) for a,b in PAIRS]+[
                    str(sum(s in states for _,s,_,_ in failures))])+' |')
            if panel=='main':
                lines.append('| 等权几何平均 | — | — | — | — | — | '+' | '.join(
                    ratio_text(geom[mode,a,b]) for a,b in PAIRS)+' | — |')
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

