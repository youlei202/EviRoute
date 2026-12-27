"""Recompute E14 with standard-library Python. Read labels only after all predictions are sealed."""
from collections import Counter, defaultdict
from pathlib import Path
import sys
from receipts import ROOT,OLD,PREV,GROUPS,check,tab,meta,read,mappings,generation,base,keys,observations
sys.path.insert(0,str(OLD))
import analyze as orig
from analyze import save,rate,summarize,compare
from cross import replay_issues

MAIN=('I','M','Q','B','C','safe_Q','safe_B','safe_C')
PAIR=MAIN[:5]
CONTRASTS=(('C','Q'),('C','B'),('B','Q'),('C','M'),('Q','M'),('M','I'),('Q','I'),('C','I'))
SAFE=(('safe_C','safe_Q'),('safe_C','safe_B'),('safe_B','safe_Q'),('safe_C','I'),('safe_Q','I'))

def outcome(observed,ref,choice,paid,probes,draft_tokens,review=None):
    paid=list(dict.fromkeys(paid))
    charges=[observed[q] for q in paid]
    ans=observed[choice] if choice else None
    if ans is not None:assert ans['label'] and choice in paid
    sql=len(charges)+len(probes)
    assert sql<=4
    hit=int(bool(ans and ans['label']==ref['label']))
    result=dict(hit=hit,wrong=int(bool(ans and ref['label'] and not hit)),unknown=int(bool(ans and not ref['label'])),
                no_output=int(ans is None),ordered=int(bool(hit and ans['order']==ref['order'])),
                correct_width=int(bool(hit and ans['cols']==ref['cols'])),sql=sql,calls=1+int(review is not None),
                tokens=sum(draft_tokens)+(sum(review) if review else 0),failed=sum(bool(v['failure']) for v in charges)+sum(bool(v['failed']) for v in probes),
                rows=sum(v['rows'] for v in charges+probes),ticks=sum(v['ticks'] for v in charges+probes),
                label=ans['label'] if ans else None,choice=choice)
    assert sum(result[k] for k in ('hit','wrong','no_output','unknown'))==1
    return result

def entry(x,gen,r,z,ref,oldrow,k):
    c=r[k]; layout=x[k]
    guard=k=='main'
    observed=observations(r,z)
    orig_step=c['steps']['profile']
    assert layout['hashes']['C']==r['request_hash'][c['prompts']['profile']]
    assert bool(c['probe'])==bool(layout['logs'])
    pre=c['prefix']
    count=int(bool(c['probe']))
    assert len(pre)+len(c['prior'])+count<=3
    if not guard:
        assert len(pre)==2 and not c['prior'] and count==1 and c['initial']==pre[0]
    def decide(a):
        if a=='M':return c['steps']['masked']
        token=layout['ids'][a]
        if token=='frozen':return orig_step
        v=gen[token]
        q=v['sql']
        return dict(sql=q,action=v['action'],tokens=[v['request_tokens'],v['output_tokens']],
                    guard=z['guards'][token] if guard else None)
    hits={}
    hits['I']=outcome(observed,ref,c['initial'],pre,c['prior'],r['draft_tokens'])
    for a in ('M',*layout['ids']):
        step=decide(a)
        q=step['sql']
        probes=(c['probe'] if a=='M' else [layout['logs']['Q' if a=='Q' else 'C']] if count else [])
        assert len(probes)==count
        valid=q and observed[q]['label'] is not None
        choice=q if valid else c['initial']
        hits[a]=outcome(observed,ref,choice,pre+([q] if q else []),c['prior']+probes,r['draft_tokens'],step['tokens'])
        if guard and a!='M':
            hits['safe_'+a]=(hits['I'] if c['early'] else
                outcome(observed,ref,c['initial'],pre,c['prior']+probes,r['draft_tokens'],step['tokens'])
                if step['guard'] else hits[a])
    oldkeys=({'I':'incumbent','M':'masked','C':'profile','safe_C':'safe_profile'} if guard else
             {'I':'pair_first','M':'pair_masked','C':'pair_profile'})
    for a,b in oldkeys.items():
        for field in orig.COST:
            if a in ('C','safe_C') and field in ('ticks','rows','failed'):continue
            assert hits[a][field]==oldrow['hits'][b][field],(x['id'],a,field)
    if layout['kind']!='set':assert hits['Q']['choice']==hits['B']['choice']
    if layout['kind'] in ('same','no_probe'):assert hits['Q']['choice']==hits['C']['choice']
    repeat='R' in hits
    u={name:oldrow[name] for name in ('id','db','source','gold_group','ordered_ref','verified','missing','strict_wrong','pool','agree_nonempty','agree_empty')}
    u.update(early=int(bool(c.get('early'))),kind=layout['kind'],visible=int(layout['hashes']['Q']!=layout['hashes']['C']),
             order_visible=int(layout['hashes']['C']!=layout['hashes']['B']),
             set_visible=int(layout['hashes']['B']!=layout['hashes']['Q']),
             max_chars=max(layout['chars'].values()),repeated=int(repeat),
             same_action=int((decide('R')['sql'],decide('R')['action'])==(orig_step['sql'],orig_step['action'])) if repeat else None,
             hits=hits)
    return u

def load(panel,m):
    maps,info,wanted=mappings(panel,m)
    gen=generation(panel,m,info,wanted)
    refs=read(OLD/panel/'references.jsonl.gz')
    archive=read(ROOT/'decisions'/f'{panel}_{m}.jsonl.gz')
    oldrows=orig.load(panel,m)
    full=[];online=[]
    for x,r,z,ref,t in zip(maps,base(panel,m),archive,refs,oldrows,strict=True):
        assert len({(v['id'],v['db']) for v in (x,r,z,ref,t)})==1
        assert ('pair' in x)==bool(r['agree'])==bool(r['pair'])
        extra={gen[key]['sql'] for key in keys(x)}-{None}-set(r['observed'])
        assert extra==set(z['extra'])
        assert set(z['guards'])==set(x['main']['ids'].values())-{'frozen'}
        full.append(entry(x,gen,r,z,ref,t,'main'))
        if r['pair']:online.append(entry(x,gen,r,z,ref,t,'pair'))
    assert len(online)==info['paired']
    return full,online

def hit(x,a):
    return x['hits'][a]['hit']
def breakdown(part,a,b):
    # Split the difference vs b by the correctness of the original answer.
    original=lambda r:hit(r,'I')
    def recovered(name):return sum(not original(r) and hit(r,name) for r in part)
    def harmed(name):return sum(original(r) and not hit(r,name) for r in part)
    win=recovered(a)-recovered(b)
    loss=harmed(a)-harmed(b)
    net=sum(hit(r,a)-hit(r,b) for r in part)
    assert win-loss==net
    return dict(arm=a,base=b,n=len(part),original=sum(map(original,part)),a_recovered=recovered(a),a_harmed=harmed(a),
                b_recovered=recovered(b),b_harmed=harmed(b),extra_recovered=win,extra_harmed=loss,net=net)

def structure(part,safe):
    prefix='safe_' if safe else ''
    c,b,q=(prefix+ch for ch in 'CBQ')
    def active(x):return not (safe and x['early'])
    def size(kind):return sum(x['kind']==kind for x in part)
    def possible(x):return active(x) and x['set_visible'] and x['verified'] and not hit(x,q)
    def gain(a,d):return sum(hit(x,a)>hit(x,d) for x in part)
    def net(a,d):return gain(a,d)-gain(d,a)
    n=len(part)
    assert net(c,q)==net(c,b)+net(b,q)
    return dict(n=n,no_probe=size('no_probe'),same=size('same'),order_only=size('order'),changed_set=size('set'),
                changed_pct=rate(size('set'),n),truncated_possible=sum(x['max_chars']==5300 for x in part),
                active_set=sum(active(x) and x['set_visible'] for x in part),
                active_order=sum(active(x) and x['order_visible'] for x in part),
                changes=sum(active(x) and x['visible'] for x in part),max_recoverable=sum(map(possible,part)),
                max_recoverable_pp=rate(sum(map(possible,part)),n),set_gain=gain(b,q),set_loss=gain(q,b),set_net=net(b,q),
                order_gain=gain(c,b),order_loss=gain(b,c),order_net=net(c,b),net=net(c,q))

def repeat(part,safe):
    p='safe_' if safe else ''
    c,q,t=(p+k for k in 'CQR')
    sub=[x for x in part if x['repeated']]
    if not sub:return None
    diff=compare(sub,t,c)
    return dict(n=len(sub),identical_action=sum(x['same_action'] for x in sub),
       answer_flip=sum(x['hits'][c]['label']!=x['hits'][t]['label'] for x in sub),
       right_flip=diff['gain']+diff['loss'],gained=diff['gain'],lost=diff['loss'],net=diff['after']-diff['before'],
       pp=diff['pp'],lo=diff['lo'],hi=diff['hi'],C=sum(hit(x,c) for x in sub),R=sum(hit(x,t) for x in sub),
       Q=sum(hit(x,q) for x in sub))

def run(folder):
    folder.mkdir(exist_ok=True,parents=True)
    stats=defaultdict(list)
    for panel,m in GROUPS:
        main,online=load(panel,m)
        bad=replay_issues(panel,m)
        skip={'bird':{'world','music_tracker'},'spider':{'address_1'}}[panel]
        for task,data in [('main',main),('online',online)]:
            group=dict(panel=panel,model=m,task=task)
            arms=MAIN if task=='main' else PAIR
            for x in data:
                row={k:v for k,v in x.items() if k not in ('hits','gold_group')}
                for a in arms+('R','safe_R'):
                    row[a]=hit(x,a) if a in x['hits'] else None
                stats['records'].append(dict(**group,**row))
            subsets=({'all':data,'strict_wrong':[x for x in data if x['strict_wrong']],'missing':[x for x in data if x['missing']]}
                if task=='main' else {'agree':data,'agree_nonempty':[x for x in data if x['agree_nonempty']],
                                      'agree_empty':[x for x in data if x['agree_empty']]})
            for label,part in subsets.items():
                meta_row=dict(**group,subset=label)
                for a in arms:
                    stats['summary'].append(dict(**meta_row,**summarize(part,a)))
                for a,b in CONTRASTS+(SAFE if task=='main' else ()):
                    stats['contrasts'].append(dict(**meta_row,**compare(part,a,b)))
                    stats['path'].append(dict(**meta_row,**breakdown(part,a,b)))
                for safe in ([1,0] if task=='main' else [0]):
                    stats['structure'].append(dict(**meta_row,safe=safe,**structure(part,safe)))
                    audit=repeat(part,safe)
                    if audit:stats['stability'].append(dict(**meta_row,safe=safe,**audit))
                if label not in ('all','agree_nonempty'):continue
                a,b=(('safe_C','safe_Q') if task=='main' else ('C','Q'))
                for name,subset in [('no_shared',[x for x in part if x['db'] not in skip]),
                                    ('no_drift',[x for x in part if x['id'] not in bad]),
                                    ('verified',[x for x in part if x['verified']]),
                                    ('changed_set',[x for x in part if x['kind']=='set']),
                                    ('order_only',[x for x in part if x['kind']=='order']),
                                    ('same',[x for x in part if x['kind'] in ('no_probe','same')])]:
                    if subset:stats['sensitivity'].append(dict(**meta_row,check=name,**compare(subset,a,b)))
                dbs=defaultdict(list)
                for x in part:dbs[x['db']].append(x)
                for db in sorted(dbs):
                    ds=dbs[db]
                    stats['bydb'].append(dict(**meta_row,db=db,n=len(ds),set_change=sum(x['kind']=='set' for x in ds),
                         **{arm:sum(hit(x,arm) for x in ds) for arm in MAIN if arm in arms},
                         **{arm:None for arm in MAIN if arm not in arms},net=sum(hit(x,a)-hit(x,b) for x in ds)))
        print('Recomputed',panel,m,len(main),len(online),flush=True)
    for name,data in stats.items():save(folder/(name+'.csv'),data)
    print({k:len(v) for k,v in stats.items()},flush=True)

def validate():
    for path in ('protocol','prompts','inputs','exec','analysis','predictions'):
        check(ROOT/(path+'.sha256'))
    for manifest in (PREV/'release.sha256',PREV/'dependencies.sha256',OLD/'release.sha256'):check(manifest)
if __name__=='__main__':
    validate()
    run(Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/'analysis')
