"""Independent controls and diagnostics using the author's two different reply simulators."""
from collections import Counter, defaultdict
from itertools import product, combinations
from pathlib import Path
import ast, gzip, json, random, statistics, sqlite3, zipfile
from functools import lru_cache
from contextlib import closing
from fixtures import HERE, REPAIRS, source, lines, reconstruct, sha, snapshot, canonical

GRID=tuple(product(range(2),repeat=2))
STATUS=('correct','wrong','abstain')
EMPTY=canonical([])

def controls(refs):
    # Load only the pinned function bodies with their declared globals. The upstream module
    # would otherwise construct a hosted API client and directories for unrelated experiments.
    env=dict(sqlite3=sqlite3,product=product,combinations=combinations)
    for name,functions in [('a2/relevance.py',['witness']),
                           ('scripts/run_e012.py',['episodes','column_profiles']),
                           ('scripts/report_e014.py',['capped'])]:
        tree=ast.parse(source(refs,'ask/'+name))
        body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in functions]
        assert len(body)==len(functions)
        exec(compile(ast.Module(body=body,type_ignores=[]),name,'exec'),env)
    return env

def table(rec):
    assert set(('id','db','model','queries','repair','kind','extra','table','refs'))<=rec.keys()
    assert len(rec['refs'])==2 and all(len(r)==2 and None not in r for r in rec['refs'])
    assert len(rec['table'])==len(rec['queries'])
    labels={}
    for q,pair in zip(rec['queries'],rec['table']):
        sig=tuple(v and v['label'] for v in pair)
        assert len(sig)==2 and labels.setdefault(q,sig)==sig
    return labels,list(map(tuple,rec['refs']))

def collect(folders,ids=None):
    groups=defaultdict(dict)
    for folder in folders:
        for record in lines(folder/'receipts.jsonl.gz'):
            key=(record['model'],record['id'],record['repair'])
            item=groups[key]
            assert record['kind'] not in item
            item[record['kind']]=record
    assert groups
    if ids is None:ids=json.loads((HERE/'fixtures.json').read_text())['ids']
    models=sorted({k[0] for k in groups})
    assert set(groups)==set(product(models,ids,REPAIRS))
    for group in groups.values():
        raw=group['raw']
        bank={}
        for rec in group.values():
            assert rec['id']==raw['id'] and rec['refs']==raw['refs'] and rec['db']==raw['db']
            assert rec['extra'] in (0,1)
            tab,_=table(rec)
            for q,v in tab.items():assert bank.setdefault(q,v)==v
    return dict(groups)

@lru_cache(maxsize=24)
def resamples(size):
    rng=random.Random(20261227)
    return [rng.choices(range(size),k=size) for _ in range(4000)]

@lru_cache(maxsize=128)
def denominators(total):
    return [sum(total[i] for i in idx) for idx in resamples(len(total))]

@lru_cache(None)
def interval(diffs,total):
    samples=[100*sum(diffs[i] for i in ix)/t for ix,t in zip(resamples(len(total)),denominators(total)) if t]
    qs=statistics.quantiles(samples,n=40,method='inclusive')
    return round(qs[0],4),round(qs[-1],4)

def summarize(a,b,groups=None):
    # Resample database names, keeping each database's whole block of original questions.
    assert a.keys()==b.keys()
    tab=Counter()
    by=defaultdict(Counter)
    for k in a:
        x=a[k]
        y=b[k]
        assert x in STATUS and y in STATUS
        tab[y+'_to_'+x]+=1
        by[k[0]].update(diff=int(x=='correct')-int(y=='correct'),n=1)
    names=sorted(by if groups is None else groups)
    assert names
    diffs=[by[name]['diff'] for name in names]
    n=[by[name]['n'] for name in names]
    def delta(ix):return 100*sum(diffs[j] for j in ix)/sum(n[j] for j in ix)
    lo,hi=interval(tuple(diffs),tuple(n))
    return dict(n=len(a),win=sum(x>0 for x in diffs),tie=sum(x==0 and y>0 for x,y in zip(diffs,n)),loss=sum(x<0 for x in diffs),
                pp=round(delta(range(len(names))),4),lo=round(lo,4),hi=round(hi,4),
                transitions={k:tab[k] for k in [x+'_to_'+y for x,y in product(STATUS,repeat=2)]})

def severity(rec):
    """Classify without looking at the repaired SQL or how any controller actually answered."""
    tab,gold=table(rec)
    full=list(tab.values())
    for user,j in GRID:
        goal=gold[user][j]
        labels=[v[j] for v in full if v[j] is not None]
        if goal in labels:
            yield ['all','has_answer']
            continue
        group=['all','missing']
        if not labels:group+=['no_answer_returned']
        elif len(set(labels))>1:group+=['conflict']
        else:
            group+=['one_success_value']
            if len(full)>=2 and len(labels)==len(full):
                group+=['unanimous_wrong']
                if len(set(full))==1 and None not in full[0]:
                    group+=['unanimous_both']
                    if full[0]==(EMPTY,EMPTY):group+=['all_empty_both']
                if not any(x[s]==gold[user][s] for x in full for s in (0,1)):
                    group+=['unanimous_no_match_either_state']
        yield group

def independent_e012(queries,pairs,gold,profiles=None,target=None,mode='two_intent'):
    """Exact E012 intent-first semantics, including zero and duplicate candidates."""
    assert mode in ('two_intent','first','observed','two_repair')
    kept={}
    spent=0
    observed=set()
    if mode=='first':
        spent=int(bool(queries))
    else:
        for sql in dict.fromkeys(queries):
            pair=pairs[sql]
            spent+=1
            if pair[0] is None or (mode=='observed' and pair[0] in observed):continue
            spent+=1
            if pair[1] is not None:
                observed.add(pair[0])
                kept.setdefault(pair,sql)
    for u,s in GRID:
        ref=gold[u]
        asked=0
        if mode=='first':val=pairs[queries[0]][0] if queries else None
        elif not kept:val=None
        else:
            ask_state_first=(mode=='two_repair' and any(v[0]!=v[1] for v in kept))
            asked+=int(ask_state_first)
            distinguish=len({v[s] for v in kept})>1 if ask_state_first else len(kept)>1
            if distinguish:
                asked+=1
                if profiles is not None:
                    assert target is not None
                    wanted=target[u]
                    chosen=next((v for v,sql in kept.items() if wanted and profiles[sql]==wanted),None)
                else:chosen=ref if ref in kept else None
            else:chosen=next(iter(kept))
            if chosen and not ask_state_first and chosen[0]!=chosen[1]:asked+=1
            val=chosen[s] if chosen else None
        status='abstain' if val is None else 'correct' if val==ref[s] else 'wrong'
        yield dict(status=status,executions=spent,questions=asked,covered=int(ref in kept))

def check_e012(rows,author):
    assert len(rows)==4
    expected=Counter(r['status'] for r in rows)
    for row in rows:
        expected.update({k:v for k,v in row.items() if k!='status'})
    for k,v in author.items():assert expected[k]==4*v,(k,expected[k],4*v)

def columns(refs,groups,data=None):
    """Extract profiles only in this offline evaluator, never in the proposal engine."""
    source(refs,'db-content.zip')
    if data is None:_,data=reconstruct(refs)
    auth=controls(refs)
    with zipfile.ZipFile(refs/'db-content.zip') as archive:
        for i,item in sorted(data.items()):
            ordered=[item['query1'],item['query2']]
            targets=list(ordered)
            for (_,j,_),group in groups.items():
                if i==j:
                    for rec in group.values():ordered.extend(rec['queries'])
            sql=list(dict.fromkeys(ordered))
            db,_=snapshot(archive,item)
            with closing(db):
                db.execute('PRAGMA query_only=ON')
                profiles=auth['column_profiles'](db,item,sql)
            # Convert E012's set of read aliases into a bitmask, retaining the representative.
            names=sorted((t.casefold(),a.casefold()) for t,mp in item['extra_map'].items() for cols in mp.values() for a in cols)
            assert len(names)==2
            def mask(q):return sum(1<<j for j,x in enumerate(names) if x in profiles[q])
            yield dict(id=i,targets=[mask(q) for q in targets],lookup={sha(q.encode()):mask(q) for q in sql})

def column_eval(groups,masks,refs=None):
    """Compare two-item prefixes under both native user models after all executions."""
    auth=controls(refs) if refs else None
    data=json.loads(source(refs,'validation.json')) if refs else None
    score=defaultdict(Counter)
    paired=defaultdict(dict)
    agreement=defaultdict(Counter)
    for (model,i,repair),group in sorted(groups.items()):
        cat=list(severity(group['raw']))
        target=masks[i]['targets']
        for kind,rec in group.items():
            queries=rec['queries'][:2]
            labels,gold=table(rec)
            masks_q={q:masks[i]['lookup'][sha(q.encode())] for q in labels}
            sim_rows=[]
            for simulator,usecols in [('full_signature',False),('column_reply',True)]:
                expected=list(independent_e012(queries,labels,gold,masks_q if usecols else None,target))
                if auth:
                    params=[]
                    if usecols:
                        qrefs=[data[i]['query1'],data[i]['query2']]
                        def decoded(mask):return frozenset(i for i in (0,1) if mask & (1<<i))
                        all_profiles={q:decoded(code) for q,code in masks_q.items()}
                        for q,v in zip(qrefs,target):assert all_profiles.setdefault(q,decoded(v))==decoded(v)
                        params=[all_profiles,qrefs]
                    check_e012(expected,auth['episodes'](queries,labels,gold,'two_intent',*params))
                sim_rows.append(expected)
                for k,((u,s),out) in enumerate(zip(GRID,expected)):
                    key=(rec['db'],i,repair,u,s)
                    assert out['executions']<=4
                    val=out['status']
                    paired[model,kind,simulator][key]=val
                    counter=score[model,kind,simulator]
                    counter.update(n=1,correct=int(val=='correct'),wrong=int(val=='wrong'),abstain=int(val=='abstain'),
                                   questions=out['questions'],sql=out['executions'],probes=rec['extra'],
                                   over4=int(out['executions']+rec['extra']>4),covered=out['covered'])
                    for name in cat[k]:
                        if name not in ('missing','unanimous_wrong','unanimous_both'):continue
                        counter[name]+=1
                        counter[name+'_correct']+=int(val=='correct')
            for x,y in zip(*sim_rows):agreement[model,kind][x['status']+'_to_'+y['status']]+=1
    diffs={}
    for (model,kind,sim),vals in sorted(paired.items()):
        if kind!='raw':
            diffs['/'.join((model,kind,sim))]=summarize(vals,paired[model,'raw',sim])
            base={'repair':'static','ground':'plain','ground_pair':'plain','revise':'blind','revise_pair':'blind'}.get(kind)
            if base and (model,base,sim) in paired:
                diffs['/'.join((model,kind,sim,'vs_'+base))]=summarize(vals,paired[model,base,sim])
    return dict(scores={'/'.join(k):v for k,v in sorted(score.items())},
                signature_to_column={'/'.join(k):v for k,v in sorted(agreement.items())},versus_raw=diffs)
