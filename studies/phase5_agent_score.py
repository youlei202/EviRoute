"""Format scores plus lower/upper bounds until independent review. No generation."""
import csv
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
from phase5_agent_verify import ROOT, RAW, OUT, RQ1, rows, read, write
from phase5_agent_lineage import Reader
from t893c_score import score, _identifiers, _target

METRICS = ('first','F','decision_ok','valid_ok','citations_ok','Y')
PANELS = ['main','sensitivity']
MODELS = ['Qwen3.6-27B','gpt-oss-120b']


def derive(cells,reader):
    seen={}
    for call,row,col,measure,version,value in cells:
        ident=(measure,version)
        if seen.setdefault(ident,value)!=value:
            return {}
    values={}
    n=seen.get(('N',-1))
    for i in reader.full:
        if ('U',i) in seen:
            n=seen['U',i]
        if i in reader.unique and ('T',i) in seen:
            n=seen['T',i]
    for i in reader.versions.values():
        u=seen.get(('U',i))
        t=seen.get(('T',i))
        if i in reader.unique and t is not None:
            u=t
        if i in reader.full and n is not None:
            u=n
        missing=seen.get(('M',i))
        extra=seen.get(('E',i))
        if n is not None and u is not None:
            missing=n-u
        if t is not None and u is not None:
            extra=t-u
        if i in reader.unique:
            extra=0
        if i in reader.full:
            missing=0
        if missing is not None and extra is not None:
            values[i]=(missing,extra)
    return values


def classify(tr,truth,reader):
    strict=score(tr,truth)
    expected,_,_=_target(truth)
    steps=tr['steps']
    tools=[x for x in steps if 'id' in x]
    available={x['id']:x for x in tools if x['reply'].get('ok')}
    submitted=(steps[-1]['action'] or {}).get('submit',{})
    cites=submitted.get('citations',[])
    valid_refs=bool(cites) and _identifiers(cites) and set(cites)<=available.keys()
    cells={}
    generated=all('explore' in x['action'] for x in tools)
    if generated:
        for i,x in available.items():
            assert not x['reply']['truncated']
            assert x['reply']['rows']==[[j,*expected[j]] for j in sorted(expected)]
            cells[i]=[(i,k,c,kind,v,val) for k,(v,m,e) in enumerate(x['reply']['rows'])
                      for c,kind,val in [(1,'M',m),(2,'E',e)]]
    else:
        for i,x in available.items():
            cells[i]=reader.evidence(x)

    def support(ids):
        facts=[cell for i in ids for cell in cells.get(i,[])]
        values=derive(facts,reader) if facts else {}
        certified=bool(facts) and values==expected
        return dict(ids=list(ids),derived=values,complete=certified)

    first=support([1] if 1 in available else [])
    full=support(list(available))
    cited=support(cites if valid_refs else [])
    full_ok=full['complete'] or first['complete'] or cited['complete']
    cited_ok=cited['complete'] and all(cells.get(i) for i in cites)
    answer=strict['decision_ok'] and strict['valid_ok']
    low=dict(strict,first=first['complete'],F=full_ok,citations_ok=cited_ok,Y=answer and cited_ok)
    high=dict(strict,first=1 in available,F=bool(available),citations_ok=valid_refs,Y=answer and valid_refs)
    if generated:
        assert all(low[m]==high[m]==strict[m] for m in METRICS)
    assert all(low[m]<=high[m] for m in METRICS)
    pending=[m for m in METRICS if low[m]!=high[m]]
    metrics=dict(paid=tr['paid'],generated=tr['generated'],tools=len(tools),model_calls=len(steps),
                 metadata=sum(x['meter']['metadata'] for x in tools),errors=len(tools)-len(available),
                 setup=tr['setup_reads'],truncated=sum(x['model']['finish']=='length' for x in steps))
    return dict(format=strict,lower=low,upper=high,pending=pending,metrics=metrics,
                evidence=dict(cells=cells,first=first,final=full,cited=cited,
                              all_left=sorted(reader.full),unique=sorted(reader.unique)))


def summarize():
    ref=read(ROOT/'results/studies/t810/checks.json')['states']
    prompts=read(RQ1/'prompts.json')
    scores={}
    readers={}
    packets={}
    for t in rows('agent.csv'):
        key,slot=t['request'],t['slot']
        record=read(RAW/'collection'/(slot+'.json'))
        trace=record['trace']
        info=json.loads(prompts[key]['messages'][1]['content'].splitlines()[-1])
        if key not in readers:
            readers[key]=Reader(dict(text=info['report_sql'],roster=info['upstream'],keys=info['business_key']),info['tables'])
        trial=classify(trace,ref[t['state']],readers[key])
        scores[slot]=dict(t,**trial)
        if trial['pending']:
            obs=[dict(id=x['id'],sql=x['action'].get('sql',x.get('host',{}).get('sql')),result=x['reply'])
                 for x in trace['steps'] if 'id' in x]
            packets[slot]=dict(report=info,observations=obs,
                citations=(trace['steps'][-1]['action'] or {}).get('submit',{}).get('citations',[]))
    assert len(scores)==552
    return scores,packets


def save_review(packets):
    # Different opaque IDs and order in each queue. Do not distribute the key or scores.
    import secrets
    mapping={}
    for queue in '12':
        p=OUT/('review'+queue)
        p.mkdir(exist_ok=False)
        mapping[queue]={secrets.token_hex(12):slot for slot in packets}
        write(p/'packets.json',{i:packets[k] for i,k in mapping[queue].items()})
        with (p/'decisions.csv').open('x') as f:
            w=csv.writer(f,lineterminator='\n')
            w.writerow(['id','first','F','cited','supporting_tool_ids','reason'])
            for i in sorted(mapping[queue]):
                w.writerow([i,'','','','',''])
    write(OUT/'review-key.json',mapping)


if __name__=='__main__':
    scores,packets=summarize()
    write(OUT/'scores.json',scores)
    save_review(packets)
    print('registered',len(scores),'awaiting review',len(packets))
