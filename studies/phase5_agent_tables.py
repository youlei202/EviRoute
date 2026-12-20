"""Reconstruct Table 5 and the B/C paired comparisons, including uncertainty."""
from phase5_agent_score import *
from phase5_agent_audit import audit
import tempfile

TITLES={'main':'主比较','sensitivity':'受控扰动'}
NAMES={'A':'通用 SQL','B':'强提示 SQL','C':'逐行合查','D':'分组合查'}


def tab(path,cols,records):
    with path.open('x') as f:
        w=csv.DictWriter(f,fieldnames=cols,lineterminator='\n')
        w.writeheader()
        w.writerows(records)


def bounds(r,k,style):
    if style=='format':
        return [int(r['format'][k])]*2
    return [int(r[a][k]) for a in ('lower','upper')]


def interval(values):
    a,b=values
    return str(a) if a==b else f'{a}–{b}'


def total(sub,k,style):
    return interval([sum(s) for s in zip(*(bounds(r,k,style) for r in sub))])


def split(pairs,k,style):
    results=Counter()
    for b,c in pairs:
        x,y=bounds(b,k,style),bounds(c,k,style)
        if x[0]!=x[1] or y[0]!=y[1]:
            results['pending']+=1
        else:
            results[{(1,1):'both',(1,0):'B_only',(0,1):'C_only',(0,0):'neither'}[x[0],y[0]]]+=1
    return {k:results[k] for k in ['both','B_only','C_only','neither','pending']}


def mean_range(pairs,style,k,weight):
    groups=defaultdict(list)
    for b,c in pairs:
        x,y=bounds(b,k,style),bounds(c,k,style)
        groups[b[weight]].append((y[0]-x[1],y[1]-x[0]))
    return [sum(sum(x[j] for x in group)/len(group) for group in groups.values())/len(groups)
            for j in (0,1)]


def produce(out,scores):
    ordered=list(scores.values())
    pairs=[]
    for b in ordered:
        if b['arm']!='B':
            continue
        c=scores[b['slot'][:-1]+'C']
        assert all(b[k]==c[k] for k in ['model','seed','state','panel','request'])
        pairs.append((b,c))
    assert len(pairs)==138
    details=[]
    for r in ordered:
        record={k:r[k] for k in ['slot','panel','state','request','model','seed','arm']}
        record.update(r['metrics'])
        for style in ['format','lower','upper']:
            for k in METRICS:
                record[style+'_'+k]=int(r[style][k])
        record['review']=' '.join(r['pending'])
        details.append(record)
    tab(out/'deliveries.csv',list(details[0]),details)
    lines=['# 表 5　固定报表的多轮调查','',
           '552 次调查均已执行。区间给出机械核验下界和允许未决项通过的上界，尚待两份独立复核。区间不是统计置信区间。各行的计费访问和生成词元均为合计，每次共同的名单认证另记一次。','',
           'A 通用 SQL，B 强提示 SQL，C 逐行合查，D 分组合查。F 衡量最终是否查齐，Y 同时要求处置方向、通过集合和证据引用正确。','']
    aggregates=[]
    individual=[]
    for style in ('equivalent','format'):
        lines+=['## '+('等价证据的暂定范围' if style=='equivalent' else '原始格式分，仅供核对'),'']
        for panel in PANELS:
            lines+=['### '+TITLES[panel],'',
                '| 模型 | 组别 | 次数 | 首次取全 | 最终查齐 F | 方向正确 | 通过集合正确 | 引用完整 | 有据结案 Y | 待核 | 计费访问 | 生成词元 |',
                '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
            for model in MODELS:
                for arm in 'ABCD':
                    sub=[x for x in ordered if (x['panel'],x['model'],x['arm'])==(panel,model,arm)]
                    assert len(sub)==(27 if panel=='main' else 42)
                    pending=sum(bool(x['pending']) for x in sub) if style=='equivalent' else 0
                    vals=[model,arm,len(sub),*[total(sub,k,style) for k in METRICS],pending,
                          *[sum(x['metrics'][k] for x in sub) for k in ('paid','generated')]]
                    lines.append('| '+' | '.join(map(str,vals))+' |')
            lines+=['']
            for model in MODELS:
                sub=[(b,c) for b,c in pairs if (b['panel'],b['model'])==(panel,model)]
                for b,c in sub:
                    d={k:b[k] for k in ('model','panel','state','seed','request')}
                    d['style']=style
                    for r in (b,c):
                        for k in METRICS:
                            d[r['arm']+'_'+k]=interval(bounds(r,k,style))
                        for k in ('model_calls','paid','generated'):
                            d[r['arm']+'_'+k]=r['metrics'][k]
                    for k in ('F','Y'):
                        d[k]=next(s for s,n in split([(b,c)],k,style).items() if n)
                    for own,other in ((b,c),(c,b)):
                        d[own['arm']+'_alone_F_and_Y']=interval([
                            bounds(own,'Y',style)[i]*(1-bounds(other,'F',style)[1-i]) for i in (0,1)])
                    if d['F']=='both':
                        d['same_F_diff_Y']='pending' if d['Y']=='pending' else int(d['Y'] in ('B_only','C_only'))
                    else:
                        d['same_F_diff_Y']='pending' if d['F']=='pending' else 0
                    individual.append(d)
                for pipe in ['all']+sorted({b['state'].split('.')[0] for b,_ in sub}):
                    for seed in ('all','11','23','47'):
                        part=[(b,c) for b,c in sub if (pipe=='all' or b['state'].split('.')[0]==pipe)
                              and (seed=='all' or b['seed']==seed)]
                        for k in ('F','Y'):
                            rec=dict(panel=panel,model=model,style=style,pipeline=pipe,seed=seed,metric=k,
                                     n=len(part),**split(part,k,style))
                            for weight in ('state','request'):
                                lo,hi=mean_range(part,style,k,weight)
                                rec[weight+'_delta_low']=lo
                                rec[weight+'_delta_high']=hi
                            for idx,arm in enumerate('BC'):
                                for m in ('model_calls','paid','generated'):
                                    rec[arm+'_'+m]=sum(pair[idx]['metrics'][m] for pair in part)
                                rec[arm+'_decision']=sum(pair[idx]['format']['decision_ok'] for pair in part)
                            aggregates.append(rec)
    lines+=['## 主要配对结果','',
            '每份状态内先平均三个种子，再对状态等权。扰动另给两份请求等权的结果。差值单位为百分点，正数表示 C 更高。','',
            '| 分组 | 模型 | 指标 | 双方通过 | 仅 B | 仅 C | 双方未通过 | 未决 | C 减 B，状态等权 | C 减 B，请求等权 |',
            '|---|---|---|---:|---:|---:|---:|---:|---:|---:|']
    for r in aggregates:
        if r['style']=='equivalent' and r['pipeline']==r['seed']=='all':
            vals=[TITLES[r['panel']],r['model'],r['metric'],r['both'],r['B_only'],r['C_only'],r['neither'],r['pending']]
            for w in ('state','request'):
                vals.append(interval([f"{r[w+'_delta_'+j]*100:.2f}" for j in ('low','high')]))
            lines.append('| '+' | '.join(map(str,vals))+' |')
    lines+=['','[逐次调查](deliveries.csv) · [逐对明细](pairs.csv) · [各管道与种子](paired_summary.csv) · [逐次证据和推导](scores.json)','']
    tab(out/'pairs.csv',list(individual[0]),individual)
    tab(out/'paired_summary.csv',list(aggregates[0]),aggregates)
    with (out/'tables.md').open('x') as f:
        f.write('\n'.join(lines))


def verify():
    assert read(OUT/'ownership.json')==audit()
    scores,packets=summarize()
    assert json.loads(json.dumps(scores))==read(OUT/'scores.json')
    keys=read(OUT/'review-key.json')
    for i in '12':
        assert set(keys[i].values())==set(packets)
        assert read(OUT/('review'+i)/'packets.json')=={j:packets[k] for j,k in keys[i].items()}
    checks=read(ROOT/'results/studies/t810/checks.json')['states']
    verified=0
    for s,r in scores.items():
        if r['arm'] not in 'CD':
            continue
        plan='row' if r['arm']=='C' else 'group'
        for step in read(RAW/'collection'/(s+'.json'))['trace']['steps']:
            if step.get('reply',{}).get('ok'):
                assert step['host']['plan']==plan
                assert hashlib.sha256(step['host']['sql'].encode()).hexdigest()==checks[r['state']]['sql_sha256'][plan]
                verified+=1
    with tempfile.TemporaryDirectory() as t:
        produce(Path(t),json.loads(json.dumps(scores,sort_keys=True)))
        for p in Path(t).iterdir():
            assert p.read_bytes()==(OUT/p.name).read_bytes(),p.name
    print('verified',len(scores),'trials,',verified,'successful program calls,',len(packets),'pending review')


if __name__=='__main__':
    if not (OUT/'tables.md').exists():
        produce(OUT,read(OUT/'scores.json'))
    verify()
