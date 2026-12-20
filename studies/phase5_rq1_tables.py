"""Build registered RQ1 tables from stored records. No model or database access."""
from collections import Counter, defaultdict
from pathlib import Path
import csv
import json

OUT = Path(__file__).resolve().parents[1]/'results/studies/phase5_rq1'
DESIGN = OUT.parent/'phase5_design'
PANELS = {'main':'主比较','sensitivity':'受控扰动','mechanism':'语义检验'}
PIPE = {'retail':'零售','sites':'站点','beans':'订单','two_keys':'双键'}
CATEGORIES = ['当前版','多算增加且漏算减少','多算增加的其他情况','多算减少','多算不变且漏算改变','两项都不变']
OUTCOMES = ['两项均对','仅漏算错','仅多算错','两项均错','未返回或无效','缺失']
ERRORS = {'exact':'通过','missing':'缺失','syntax_or_binding':'语法或绑定','permission':'权限或表达式限制',
          'timeout':'超时','truncated':'截断','format':'格式','duplicates':'重号','inventory':'编号集合','numeric':'数值'}


def load(p):
    return json.loads(p.read_bytes())


def table(path, header, records):
    with path.open('x') as f:
        w = csv.writer(f)
        w.writerow(header)
        for row in records:
            assert len(row)==len(header)
            w.writerow(row)


def category(j, prev, cur):
    if not j:
        return 0
    a,b = prev
    c,d = cur
    if d>b:
        return 1 if c<a else 2
    return 3 if d<b else 4 if c!=a else 5


def coverage(ref, reqs):
    totals = defaultdict(Counter)
    for key, states in ref.items():
        spec = reqs[key]
        pipe = spec['pipeline'] if spec['panel']!='mechanism' else key
        for source in (pipe,'合计'):
            counts = totals[spec['panel'],source]
            counts['requests']+=1
            for v in states.values():
                a = v['after']
                counts['states']+=1
                counts['versions']+=len(a)
                counts['multiple']+=len(a)>2
                counts['changes']+=sum(x[1]!=a[0][1] for x in a[1:])
                label = 'ok' if not any(a[0]) else 'fixed' if [0,0] in a[1:] else 'unfixable'
                counts[label]+=1
    return totals


def report():
    protocol = load(DESIGN/'protocol.json')
    models,seeds = list(protocol['models']),list(map(str,protocol['seeds']))
    reqs = load(DESIGN/'requests.json')
    with (DESIGN/'rq1.csv').open() as f:
        schedule = list(csv.DictReader(f))
    reference = load(OUT/'reference.json')
    ref = reference['states']
    scores = {**load(OUT/'row-scores.json'),**load(OUT/'models-scores.json')}
    assert len(scores)==105 and set(scores)=={r['slot'] for r in schedule}
    inventory = load(OUT/'row-delivery.json')
    inventory_ok = sum(inventory['p51-gen-'+k]['versions']==reference['versions'][k] for k in reqs)
    state_order = {r['state']:i for i,r in enumerate(csv.DictReader((DESIGN/'inputs.csv').read_text().splitlines()))}
    results, details, sem = {}, [], defaultdict(Counter)
    for r in schedule:
        slot, key, panel = r['slot'],r['request'],r['panel']
        model, seed = r['model'] or 'row',r['seed']
        assert scores[slot].keys()==ref[key].keys()
        errors = []
        n = 0
        for state in sorted(scores[slot],key=lambda s:state_order.get(s,s)):
            actual = scores[slot][state]
            errors.extend(actual['flags'])
            n += not actual['flags']
            expected = ref[key][state]['after']
            if not actual['flags']:
                assert actual['values']==expected
            for j,(v,e) in enumerate(zip(actual['values'], expected,strict=True)):
                outcome = (5 if 'missing' in actual['flags'] else 4) if v is None else int(v[0]!=e[0])+2*int(v[1]!=e[1])
                c = category(j,expected[0],e)
                for source in [reqs[key]['pipeline'],'all']:
                    sem[panel,source,model,seed,c][outcome]+=1
        label = errors[0] if errors else 'exact'
        results[key,model,seed] = label
        details.append([slot,panel,key,reqs[key]['pipeline'],model,seed,n,len(ref[key]),label,','.join(dict.fromkeys(errors))])
    table(OUT/'deliveries.csv',['slot','panel','request','pipeline','model','seed','states_correct','states','first','flags'],details)
    lines = ['# RQ1 首次交付结果','', '按冻结的 [phase5.1-v1](../../../studies/phase5_design.md) 汇总。程序只生成一次，表中复用同一结果。各组分开统计。','',
             '## 表 1　数据范围','',
             '| 分组 | 来源 | 请求 | 状态 | 版本 | 当前合格 | 需改且单改可恢复 | 无可行单改 | 未决 | 至少两处可改 | 多算量改变的单改 |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    counts = coverage(ref,reqs)
    for p in PANELS:
        for panel,source in sorted(counts,key=lambda k:k[1]=='合计'):
            if panel==p:
                a = counts[panel,source]
                assert a['states']==a['ok']+a['fixed']+a['unfixable']
                lines.append('| '+' | '.join([PANELS[p],PIPE.get(source,source)]+[str(a[x]) for x in
                    'requests states versions ok fixed unfixable undecided multiple changes'.split()])+' |')
    lines += ['', '## 表 2　首次完整交付','',f'程序的候选清单及顺序与独立枚举一致的请求有 {inventory_ok}/15。每份请求在全部绑定状态上都正确才算成功。差值单位为百分点，按程序减模型计算。','',
              '| 分组 | 模型 | 种子 | 请求 | 程序成功 | 模型成功 | 仅程序 | 仅模型 | 都成功 | 都失败 | 缺失 | 差值或区间 |',
              '|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    avg = []
    for p in PANELS:
        keys = sorted(k for k in reqs if reqs[k]['panel']==p)
        n = len(keys)
        for m in models:
            total = 0
            missing = 0
            for s in seeds:
                pairs = Counter((results[k,'row','']=='exact',results[k,m,s]=='exact') for k in keys if results[k,m,s]!='missing')
                lost=n-sum(pairs.values())
                a,b,c,d = (pairs[t] for t in [(True,False),(False,True),(True,True),(False,False)])
                correct = sum(results[k,'row','']=='exact' for k in keys)
                diff = correct-b-c
                interval = f'{100*diff/n:.1f}' if not lost else f'{100*(diff-lost)/n:.1f} 至 {100*diff/n:.1f}'
                lines.append(f'| {PANELS[p]} | {m} | {s} | {n} | {correct} | {b+c} | {a} | {b} | {c} | {d} | {lost} | {interval} |')
                total += b+c
                missing += lost
            stable = sum(all(results[k,m,s]=='exact' for s in seeds) for k in keys)
            denom=n*len(seeds)
            rate=lambda x:f'{100*x/denom:.1f}'
            span=lambda a,b:rate(a) if not missing else rate(a)+' 至 '+rate(b)
            diff=3*correct-total
            avg.append(f'| {PANELS[p]} | {m} | {100*correct/n:.1f} | {span(total,total+missing)} | {span(diff-missing,diff)} | {stable}/{n} |')
    lines += ['', '| 分组 | 模型 | 程序成功率 % | 模型三次平均 % | 差值或区间 | 模型三次全对 |','|---|---|---:|---:|---:|---:|', *avg,
              '', '### 逐请求结果','', '模型各列按种子 11、23、47 的顺序列出首个失败原因。所有标记见[逐次记录](deliveries.csv)。','',
              '| 分组 | 来源 | 请求 | 程序 | '+' | '.join(models)+' |','|---|---|---|---|---|---|']
    for p in PANELS:
        for k in sorted(k for k in reqs if reqs[k]['panel']==p):
            labels = ['、'.join(ERRORS[results[k,m,s]] for s in seeds) for m in models]
            lines.append('| '+' | '.join([PANELS[p],PIPE[reqs[k]['pipeline']],k,ERRORS[results[k,'row','']],*labels])+' |')
    lines += ['', '## 表 3　核验内容','', '按版本统计。未交付有效编号的行单列。以下为各组覆盖的候选数和程序正确数，详见[按模型、种子和管道分列的完整表](semantic.csv)。分母为零表示没有覆盖该情况。','',
              '| 分组 | 版本类别 | 分母 | 程序两项均对 |','|---|---|---:|---:|']
    records=[]
    for p in PANELS:
        for source in ['all',*sorted({x['pipeline'] for x in reqs.values() if x['panel']==p})]:
            for m,s in [('row','')]+[(m,s) for m in models for s in seeds]:
                for i,c in enumerate(CATEGORIES):
                    counts = sem[p,source,m,s,i]
                    n = sum(counts.values())
                    assert n==sum(sem[p,source,'row','',i].values())
                    records.append([p,source,m,s,c,n,*[counts[j] for j in range(6)]])
                    if source=='all' and m=='row':
                        lines.append(f'| {PANELS[p]} | {c} | {n} | {counts[0] if n else "不覆盖"} |')
    table(OUT/'semantic.csv',['panel','source','method','seed','类别','分母',*OUTCOMES],records)
    with (OUT/'tables.md').open('x') as f:
        f.write('\n'.join(lines)+'\n')


if __name__=='__main__':
    report()
