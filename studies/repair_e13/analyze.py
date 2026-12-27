"""Recompute E13 including matched E12 arms and the new masked online arm from the released SQL receipts. No database or GPU."""
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
import csv, gzip, hashlib, json, math, sys
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'repair_e11b_eval'))
from evaluate import save, pct, resamples, read, rate
MODELS=('32B','Gemma31B')
OLD=HERE.parent/'repair_e12'
RULES=('FEQ','SQLPrompt','ExpeSQL','Freq','Vote','Refine')
ARMS=('incumbent','masked','profile','joint','safe_profile','safe_joint','selective')
PAIRS=('pair_first','pair_masked','pair_profile','pair_joint','pair_selective')
DESIGN=(('selective','safe_profile'),('selective','safe_joint'),('safe_joint','safe_profile'),
        ('joint','profile'),('profile','masked'),('selective','incumbent'),('selective','Vote'),('joint','masked'))
PDESIGN=(('pair_selective','pair_profile'),('pair_selective','pair_joint'),
         ('pair_joint','pair_profile'),('pair_selective','pair_first'),('pair_profile','pair_first'),
         ('pair_masked','pair_first'),('pair_profile','pair_masked'),('pair_joint','pair_first'),
         ('pair_joint','pair_masked'))
COST=('hit','wrong','no_output','unknown','ordered','correct_width','sql','rows','ticks','calls','tokens','failed')

def load(panel,m):
    folder=HERE/panel
    lock=json.loads((folder/'manifest.json').read_text())
    refs=list(read(folder/'references.jsonl.gz'))
    src=OLD/panel if m=='32B' else folder
    records=list(read(src/f'decisions_{m}.jsonl.gz'))
    supplement={r['id']:r for r in read(folder/'qwen_masked.jsonl.gz')} if m=='32B' else {}
    if m=='32B':
        assert set(supplement)=={r['id'] for r in records if r['agree']}
        for i,z in supplement.items():
            r=records[i]
            assert r['db']==z['db']
            step=z['step'];q=step['sql']
            if q:
                assert r['observed'].setdefault(q,z['observed'])==z['observed']
            r['pair']['steps']['masked']=step
    assert len(records)==len(refs)==lock['n']
    rows=[]
    for i,(r,ref) in enumerate(zip(records,refs,strict=True)):
        assert ref['id']==r['id']==i and ref['db']==r['db']
        actual=r['observed']
        raw=r['raw']
        distinct=list(dict.fromkeys(raw))
        gold=ref['label']
        labels=[actual[q]['label'] for q in distinct]
        valid=set(labels)-{None}
        votes=Counter(labels)
        missing=bool(gold and ref['rows'] and not any(ref['contains_'+m]))
        strict=bool(missing and len(labels)>1 and None not in votes and len(valid)==1)
        route=r['main']
        active=route['signals'] if not route['early'] else []
        x=dict(id=i,source=lock['source_ids'][i],db=r['db'],gold_group=ref['query_sha'],all=1,
               verified=int(bool(gold)),empty=int(bool(gold and not ref['rows'])),zero=int(ref['zero']),
               ordered_ref=int(bool(ref['ordered'])),nonempty=int(bool(gold and ref['rows'])),
               missing=int(missing),strict_wrong=int(strict),agree=int(r['agree']),
               pool=int(gold in valid),mix=int(gold in valid and len(valid)>1),
               alert=int(bool(active)),no_alert=int(not active),signals='|'.join(active),
               variant=int('variant' in active),loss=int('loss' in active),fanout=int('fanout' in active),
               checked=int(bool(route['checks'] and sum(route['checks'][1:])>0)),
               probe_failed=int(any(t['failed'] for t in route['probe'])),
               pair_alert=int(bool(r['pair'] and r['pair']['signals'])),hits={})
        x['agree_empty']=x['agree_nonempty']=0
        if r['pair']:
            left,right=r['pair']['prefix']
            assert actual[left]['rows']==actual[right]['rows']
            x['agree_empty']=int(actual[left]['rows']==0)
            x['agree_nonempty']=int(actual[left]['rows']>0)
        def outcome(name,q,paid,probes=(),review=None):
            ans=actual[q] if q is not None else None
            if ans is not None:assert ans['label']
            hit=int(bool(ans and ans['label']==gold))
            charged=[actual[z] for z in dict.fromkeys(paid)]
            cost=len(charged)+len(probes)
            assert cost<=4 and (q is None or q in paid)
            info=dict(hit=hit,wrong=int(bool(ans and gold and not hit)),unknown=int(bool(ans and not gold)),
                      no_output=int(ans is None),ordered=int(bool(hit and ans['order']==ref['order'])),
                      correct_width=int(bool(hit and ans['cols']==ref['cols'])),
                      sql=cost,rows=sum(z['rows'] for z in charged+list(probes)),
                      ticks=sum(z['ticks'] for z in charged+list(probes)),calls=1+int(review is not None),
                      tokens=sum(r['draft_tokens'])+(sum(review['tokens']) if review else 0),
                      failed=sum(bool(z['failure']) for z in charged)+sum(z['failed'] for z in probes))
            assert sum(info[k] for k in ('hit','wrong','unknown','no_output'))==1
            x['hits'][name]=info
        for rule,(key,n) in r['selectors'].items():
            outcome(rule,None if key is None else raw[key],distinct[:n])
        sel=[x['hits'][k]['hit'] for k in RULES]
        x['split']=int(min(sel)!=max(sel))
        assert x['split']<=x['mix']<=x['pool']
        def initial(name,c):outcome(name,c['initial'],c['prefix'],c['prior'])
        def apply(name,c,style,guard=False):
            if guard and c.get('early'):
                initial(name,c)
                return
            s=c['steps'][style]
            paid=c['prefix'].copy()
            if s['sql'] and not (guard and s['guard']):paid.append(s['sql'])
            outcome(name,s['guarded'] if guard else s['choice'],paid,c['prior']+c['probe'],s)
        initial('incumbent',route)
        for arm in ('masked','profile','joint'):apply(arm,route,arm)
        for arm in ('profile','joint'):apply('safe_'+arm,route,arm,True)
        apply('selective',route,route['route'],True)
        assert x['hits']['selective']==x['hits']['safe_joint' if active else 'safe_profile']
        if r['pair']:
            c=r['pair']
            initial('pair_first',c)
            for arm in ('masked','profile','joint'):apply('pair_'+arm,c,arm)
            apply('pair_selective',c,c['route'])
            x['pair_right']=x['hits']['pair_first']['hit']
            x['pair_wrong']=x['hits']['pair_first']['wrong']
            x['pair_unknown']=x['hits']['pair_first']['unknown']
        assert bool(r['pair'])==bool(r['agree'])
        rows.append(x)
    return rows

def compare(part,a,b):
    delta=[x['hits'][a]['hit']-x['hits'][b]['hit'] for x in part]
    by=defaultdict(list)
    for x,d in zip(part,delta):by[x['db']].append(d)
    groups=sorted(by);n=len(delta)
    ds=[sum(by[g]) for g in groups]
    sizes=[len(by[g]) for g in groups]
    dist=[100*sum(map(ds.__getitem__,k))/sum(map(sizes.__getitem__,k))
          for k in resamples(len(groups))] if len(groups)>=2 else []
    leave=[100*(sum(ds)-v)/(n-size) for size,v in zip(sizes,ds) if size<n]
    before=sum(x['hits'][b]['hit'] for x in part)
    return dict(arm=a,base=b,n=n,dbs=len(by),before=before,after=before+sum(ds),
                gain=delta.count(1),loss=delta.count(-1),pp=rate(sum(ds),n),
                lo=pct(dist,.025),hi=pct(dist,.975),lo9875=pct(dist,.00625),hi9875=pct(dist,.99375),
                gain_dbs=len({x['db'] for x,d in zip(part,delta) if d==1}),
                loss_dbs=len({x['db'] for x,d in zip(part,delta) if d==-1}),
                net_win_dbs=sum(d>0 for d in ds),net_loss_dbs=sum(d<0 for d in ds),
                min_leave=round(min(leave),5) if leave else None,
                max_leave=round(max(leave),5) if leave else None)

def summarize(part,arm):
    n=len(part)
    totals={k:sum(r['hits'][arm][k] for r in part) for k in COST}
    weight=Counter((x['db'],x['gold_group']) for x in part)
    balanced=sum(r['hits'][arm]['hit']/weight[r['db'],r['gold_group']] for r in part)/len(weight)
    databases=defaultdict(list)
    for x in part:databases[x['db']].append(x['hits'][arm]['hit'])
    ordered_delta=sum(x['hits'][arm]['hit']-x['hits'][arm]['ordered'] for x in part if x['ordered_ref'])
    width_delta=totals['hit']-totals['correct_width']
    return dict(arm=arm,n=n,**totals,accuracy=rate(totals['hit'],n),
                delivered=rate(n-totals['no_output'],n),mean_sql=round(totals['sql']/n,4),
                max_sql=max(r['hits'][arm]['sql'] for r in part),mean_tokens=round(totals['tokens']/n,2),
                n_groups=len(weight),equal_sql=round(100*balanced,6),
                equal_db=round(100*mean(mean(a) for a in databases.values()),6),
                ranked_order=rate(totals['hit']-ordered_delta,n),
                empty_width=rate(totals['hit']-width_delta,n))

def diagnostics(part,online):
    s,j,a=('pair_profile','pair_joint','pair_selective') if online else ('safe_profile','safe_joint','selective')
    signals='pair_alert' if online else 'alert'
    active=[r for r in part if r[signals]]
    direct=compare(part,j,s)
    routed=compare(part,a,s)
    n=len(part)
    ok1=len(active)>=100 and len({r['db'] for r in active})>=10
    ok2=.1*n<=direct['before']<=.9*n
    ok3=min(direct['gain'],direct['loss'])>=n*.01 and min(direct['gain_dbs'],direct['loss_dbs'])>=5
    return dict(task='online' if online else 'main',n=n,dbs=len({r['db'] for r in part}),
                trigger=len(active),trigger_dbs=len({r['db'] for r in active}),
                sample=direct['before'],joint=direct['after'],only_sample=direct['loss'],only_joint=direct['gain'],
                only_sample_dbs=direct['loss_dbs'],only_joint_dbs=direct['gain_dbs'],
                union=direct['before']+direct['gain'],neither=n-direct['before']-direct['gain'],
                selective=routed['after'],recovered=routed['gain'],broken=routed['loss'],
                alert_ok=int(ok1),range_ok=int(ok2),both_ok=int(ok3),match=int(ok1 and ok2 and ok3),
                wide=int(routed['lo']<=-2 and routed['hi']>=2))

def run(folder):
    folder.mkdir(exist_ok=True,parents=True)
    stats,contrasts,markers,raw,bydb,records=[],[],[],[],[],[]
    for p in ('spider','bird'):
        for m in MODELS:
            rows=load(p,m)
            meta=dict(panel=p,model=m)
            raw.append(dict(**meta,n=len(rows),**{k:sum(r[k] for r in rows) for k in
                ('verified','empty','zero','pool','mix','split','missing','strict_wrong','agree','agree_empty','agree_nonempty','checked','alert','variant','loss','fanout','probe_failed')},
                **{k:sum(r['hits'][k]['hit'] for r in rows) for k in RULES}))
            for x in rows:
                fields={k:v for k,v in x.items() if k not in ('hits','gold_group','pair_right','pair_wrong','pair_unknown')}
                records.append(dict(**meta,**fields,**{a:x['hits'].get(a,{}).get('hit') for a in (*RULES,*ARMS,*PAIRS)}))
            for db in sorted({x['db'] for x in rows}):
                g=[r for r in rows if r['db']==db]
                bydb.append(dict(**meta,db=db,n=len(g),alerts=sum(x['alert'] for x in g),
                       **{a:sum(x['hits'][a]['hit'] for x in g) for a in ARMS},
                       joint_only=sum(x['hits']['safe_joint']['hit']>x['hits']['safe_profile']['hit'] for x in g),
                       sample_only=sum(x['hits']['safe_joint']['hit']<x['hits']['safe_profile']['hit'] for x in g)))
            for online in (False,True):
                pool=[r for r in rows if not online or r['agree']]
                if not pool:continue
                markers.append(dict(**meta,**diagnostics(pool,online)))
                subsets=('agree','agree_empty','agree_nonempty','pair_right','pair_wrong','pair_unknown','pair_alert','strict_wrong') if online else (
                    'all','verified','nonempty','missing','strict_wrong','alert','no_alert','variant','loss','fanout','empty','zero')
                for k in subsets:
                    part=[x for x in pool if x[k]]
                    if not part:continue
                    key=dict(**meta,task='online' if online else 'main',subset=k)
                    for arm in (PAIRS if online else (*RULES,*ARMS)):
                        stats.append(dict(**key,**summarize(part,arm)))
                    for a,b in (PDESIGN if online else DESIGN):
                        contrasts.append(dict(**key,**compare(part,a,b)))
    for name,out in [('summary',stats),('contrasts',contrasts),('suitability',markers),
                     ('raw',raw),('bydb',bydb),('records',records)]:
        save(folder/f'{name}.csv',out)
    print('Recomputed',len(records),'requests and',len(contrasts),'paired rows.')
if __name__=='__main__':run(Path(sys.argv[1]) if len(sys.argv)>1 else HERE/'analysis')
