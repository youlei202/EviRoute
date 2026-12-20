"""Reproduce the paired summaries with no third-party packages."""
from backend import P,MODELS,lines,js,json,hashlib
import collections, random, functools
Counter=collections.Counter
DATA=P.parent/'research'
def split(src):
    ordered=sorted(set(src),key=lambda s:hashlib.sha256(s.encode()).digest())
    return ordered[len(ordered)//3:]
def pct(seq):return round(100*sum(seq)/len(seq),2)
@functools.lru_cache(maxsize=256)
def interval(vals):
    # Sorting does not change the empirical distribution.
    rng=random.Random(27419)
    z=sorted(sum(rng.choices(vals,k=len(vals))) for _ in range(10000))
    return [round(100*z[i]/len(vals),2) for i in [250,9749]]
def paired(left,right,ids):
    dif=[(left[c,0]-right[c,0]+left[c,1]-right[c,1])/2 for c in ids]
    return dict(pp=pct(dif),resample=interval(tuple(sorted(dif))),plus=sum(x>0 for x in dif),
                minus=sum(x<0 for x in dif),tied=sum(x==0 for x in dif))
def evidence(items,ids):
    return {(c,v):items[c,v]['F'] for c in ids for v in [0,1]}
def stats(rows,ids,reference=None):
    G=collections.defaultdict(dict)
    for r in rows:
        if r['case'] in ids:G[r['arm']][r['case'],r['order']]=r
    result={}
    for arm,group in G.items():
        assert len(group)==len(ids)*2
        k=int(arm not in ('natural','open'))
        first=lambda r:r['steps'][k]
        z=list(group.values())
        result[arm]=dict(F=sum(r['F'] for r in z),rate=pct([r['F'] for r in z]),
          Y=sum(r['Y'] for r in z) if 'Y' in z[0] else None,
          variants=len(z),cases=len(ids),purchase=dict(Counter(first(r).split()[0] for r in z)),
          mean_paid=round(sum(r['paid'] for r in z)/len(z),3),traces_with_invalid=sum('INVALID' in r['steps'] for r in z),
          outcomes=dict(Counter(r['report_status'] for r in z if 'report_status' in r)),
          distinct_first_inputs=len({r['prompt_keys'][0] for r in z}),
          reverse_choice_changes=sum(first(group[c,0])!=first(group[c,1]) for c in ids),
          reverse_F_changes=sum(group[c,0]['F']!=group[c,1]['F'] for c in ids))
    comparisons={}
    for label in ('','NET-','COUNT-'):
        if label+'seen' not in G:continue
        obs,hide=G[label+'seen'],G[label+'delayed']
        pairs=paired(evidence(obs,ids),evidence(hide,ids),ids)
        pairs['n_same_order_trials_change_purchase']=sum(r['steps'][1]!=hide[i]['steps'][1] for i,r in obs.items())
        pairs['n_seen_only_on_presentation']=sum(r['F']>hide[i]['F'] for i,r in obs.items())
        pairs['n_delayed_only_on_presentation']=sum(r['F']<hide[i]['F'] for i,r in obs.items())
        comparisons[label+'seen_minus_delayed']=pairs
        if 'natural' in G:comparisons[label+'seen_minus_natural']=paired(evidence(obs,ids),evidence(G['natural'],ids),ids)
    if reference and 'seen' in G:
        read=lambda a:evidence(G[a],ids)
        base=lambda p:{i:reference[i[0],p] for i in read('seen')}
        comparisons['rule_seen_minus_agent_seen']=paired(base('preview'),read('seen'),ids)
        comparisons['rule_delay_minus_agent_delay']=paired(base('delay'),read('delayed'),ids)
        def delta(A,B):return {i:v-B[i] for i,v in A.items()}
        comparisons['D_rule_minus_D_model']=paired(delta(base('preview'),base('delay')),delta(read('seen'),read('delayed')),ids)
    return dict(arms=result,contrasts=comparisons)
def assemble(alias):
    rows=list(lines(P/'output'/(alias+'-public.jsonl')))
    extra=list(lines(P/'probes'/(alias+'-calls.jsonl')))
    ref={(z['case_id'],z['policy']):z['F'] for z in lines(DATA/'query-ledger.jsonl') if z['band']=='main'}
    out={}
    for label,rs in [('main',rows),('commands',extra)]:
        if not rs:continue
        for src in ['flights','rayyan']:
            ids=sorted({z['case'] for z in rs if z['dataset']==src})
            for part,subset in [('comparison',split(ids)),('all',ids)]:
                out['/'.join([label,src,part])]=stats(rs,subset,ref)
    ledger=list(lines(P/'output'/(alias+'-ledger.jsonl')))
    if ledger:out['ledger']=stats(ledger,sorted({z['case'] for z in ledger}))
    return out
if __name__=='__main__':
    combined={}
    for alias in MODELS:
        if not (P/'output'/(alias+'-public.jsonl')).exists():continue
        combined[alias]=assemble(alias)
        for label,s in combined[alias].items():
            if label.endswith('/all'):continue
            print(alias,label,{a:[r['F'],r['Y'],r['variants'],r['reverse_F_changes'],r['traces_with_invalid']] for a,r in s['arms'].items()})
            if 'seen' in s['arms']:
                print('natural first',s['arms']['natural']['purchase'],'read effect',s['contrasts']['seen_minus_delayed'],'D diff',s['contrasts']['D_rule_minus_D_model'])
                if 'open' in s['arms']:print('open',s['arms']['open']['purchase'])
    (P/'summary.json').write_text(json.dumps(combined,indent=2,ensure_ascii=False)+'\n')
