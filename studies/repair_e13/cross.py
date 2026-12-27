"""Cross-model contrasts on the same IDs and two diagnostics fixed in PLAN.md."""
from collections import Counter, defaultdict
from pathlib import Path
import json, sys
from analyze import HERE, OLD, MODELS, PAIRS, PDESIGN, ARMS, DESIGN, load, compare, summarize, read, save, rate, pct, resamples

def interval(values,db):
    totals=defaultdict(list)
    for d,v in zip(db,values,strict=True):
        totals[d].append(v)
    keys=sorted(totals)
    sums=[sum(totals[d]) for d in keys]
    sizes=[len(totals[d]) for d in keys]
    boot=[100*sum(map(sums.__getitem__,k))/sum(map(sizes.__getitem__,k))
          for k in resamples(len(keys))] if len(keys)>1 else []
    return dict(n=len(values),dbs=len(keys),delta_pp=rate(sum(sums),len(values)),
                lo=pct(boot,.025),hi=pct(boot,.975),lo9875=pct(boot,.00625),hi9875=pct(boot,.99375))

def exposure(panel,model):
    src=OLD if model=='32B' else HERE
    rows=list(read(src/panel/f'decisions_{model}.jsonl.gz'))
    draft=Counter(r['draft_action'] for r in rows)
    review=Counter()
    for path in (src/panel/'generation').glob(f'*review_{model}_*.jsonl'):
        review.update(r['action'] for r in read(path))
    if model=='32B':
        review.update(r['action'] for r in read(HERE/panel/'generation'/f'{panel}mask_32B_0.jsonl'))
    enough=sum(len(set(r['raw']))>=2 for r in rows)
    first_two=sum(len(set(r['raw']))>=2 and all(r['observed'][q]['label'] is not None
                  for q in list(dict.fromkeys(r['raw']))[:2]) for r in rows)
    agree=[r for r in rows if r['agree']]
    empty=sum(r['observed'][r['pair']['initial']]['rows']==0 for r in agree)
    return dict(panel=panel,model=model,n=len(rows),draft_ok=draft['ok'],distinct_pair=enough,
                both_executed=first_two,agree=len(agree),agree_empty=empty,agree_nonempty=len(agree)-empty,
                unique_reviews=sum(review.values()),**{'review_'+s:review[s] for s in
                ('sql','keep','invalid','incomplete','overlength')})

def matched(panel,rows):
    q,g=(rows[m] for m in MODELS)
    assert all((a['id'],a['source'],a['db'],a['gold_group'])==(b['id'],b['source'],b['db'],b['gold_group'])
               for a,b in zip(q,g,strict=True))
    for k in ('all','agree','agree_empty','agree_nonempty'):
        ix=[i for i in range(len(q)) if q[i][k] and g[i][k]]
        if not ix:continue
        for arm,base in (DESIGN if k=='all' else PDESIGN):
            def hit(model,i,arm):return model[i]['hits'][arm]['hit']
            def delta(model,i):return hit(model,i,arm)-hit(model,i,base)
            d=[delta(g,i)-delta(q,i) for i in ix]
            result=dict(panel=panel,subset=k,arm=arm,base=base,
                        **interval(d,[q[i]['db'] for i in ix]))
            for model,prefix in ((q,'qwen'),(g,'gemma')):
                for name,method in (('base',base),('arm',arm)):
                    result[prefix+'_'+name]=sum(hit(model,i,method) for i in ix)
                result[prefix+'_net']=sum(delta(model,i) for i in ix)
                result[prefix+'_pp']=rate(result[prefix+'_net'],len(ix))
            yield result

def replay_issues(panel,model):
    src=OLD if model=='32B' else HERE
    bad=set()
    for kind,fields in ((model,('prompt','route','cost','label')),('online',('agreement','prompt','query','label','cost'))):
        path=src/'replay'/f'{panel}_{kind}.jsonl.gz'
        if not path.exists():raise FileNotFoundError(path)
        bad.update(x['id'] for x in read(path) if not all(x[k] for k in fields))
    return bad

def sensitivity(panel,model,rows):
    skip={'bird':{'world','music_tracker'},'spider':{'address_1'}}[panel]
    drift=replay_issues(panel,model)
    for reason,filtered in [('no_shared',[r for r in rows if r['db'] not in skip]),
                            ('no_drift',[r for r in rows if r['id'] not in drift]),
                            ('verified',[r for r in rows if r['verified']])]:
        for k in ('agree','agree_nonempty','all'):
            part=[r for r in filtered if r[k]]
            for arm,base in ((('selective','safe_profile'),('selective','safe_joint'),('profile','masked'))
                             if k=='all' else (('pair_joint','pair_first'),('pair_joint','pair_profile'),
                                               ('pair_profile','pair_masked'),('pair_joint','pair_masked'))):
                yield dict(panel=panel,model=model,check=reason,subset=k,**compare(part,arm,base))

def run(folder):
    folder.mkdir(exist_ok=True,parents=True)
    paired=[];controls=[];counts=[];pool=[];bydb=[]
    for panel in ('bird','spider'):
        rows={m:load(panel,m) for m in MODELS}
        paired.extend(matched(panel,rows))
        for m,data in rows.items():
            counts.append(exposure(panel,m))
            controls.extend(sensitivity(panel,m,data))
            n=len(data);oracle=sum(x['pool'] for x in data)
            for a in ARMS:
                outside=sum(not r['pool'] and r['hits'][a]['hit'] for r in data)
                missed=sum(r['pool'] and not r['hits'][a]['hit'] for r in data)
                hits=sum(r['hits'][a]['hit'] for r in data)
                assert hits==oracle+outside-missed
                pool.append(dict(panel=panel,model=m,arm=a,n=n,pool_correct=oracle,hits=hits,
                                 outside_hit=outside,inside_miss=missed,net=hits-oracle,pp=rate(hits-oracle,n)))
            for db in sorted({x['db'] for x in data}):
                for sub in ('agree_empty','agree_nonempty'):
                    part=[x for x in data if x['db']==db and x[sub]]
                    bydb.append(dict(panel=panel,model=m,db=db,subset=sub,n=len(part),
                                **{a:sum(x['hits'][a]['hit'] for x in part) for a in PAIRS}))
    for name,r in [('matched',paired),('controls',controls),('funnel',counts),('pool',pool),('online_bydb',bydb)]:
        save(folder/f'{name}.csv',r)
    print('Matched contrasts',len(paired),'sensitivity checks',len(controls),flush=True)

if __name__=='__main__':run(Path(sys.argv[1]) if len(sys.argv)>1 else HERE/'analysis')
