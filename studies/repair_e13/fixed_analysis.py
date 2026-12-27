"""Offline cross-over analysis. Vary only the reviewer, fixing the Gemma prefix."""
import json, csv, sys, hashlib
from pathlib import Path
from analyze import HERE, OLD, PAIRS, PDESIGN, load, read, save, compare, rate
from cross import interval

def sha(path):
    with path.open('rb') as fp:return hashlib.file_digest(fp,'sha256').hexdigest()

def validate(panel):
    base=HERE/'fixed'
    meta=json.loads((base/f'{panel}same_32B_0.json').read_text())
    inputs=json.loads((base/f'{panel}_inputs.json').read_text())
    assert meta['input_sha']==inputs['file_sha'] and meta['output_sha']==sha(base/f'{panel}same_32B_0.jsonl')
    assert meta['code_sha']==sha(HERE/'qwen_infer.py') and meta['prompt_sha']==sha(HERE.parent/'repair_e11c/prompt.py')
    assert (meta['temperature'],meta['thinking'],meta['limit'],meta['model'],meta['gpu'])==(0,1536,3072,'32B','NVIDIA B200')
    gen={r['id']:r for r in read(base/f'{panel}same_32B_0.jsonl')}
    assert len(gen)==meta['count']==inputs['prompts']
    answers={r['id']:r for r in read(base/f'{panel}_qwen.jsonl.gz')}
    records=list(read(HERE/panel/'decisions_Gemma31B.jsonl.gz'))
    refs=read(HERE/panel/'references.jsonl.gz')
    rows=load(panel,'Gemma31B')
    assert sorted(answers)==[x['id'] for x in rows if x['agree']]
    seen=set()
    for r,ref,row in zip(records,refs,rows,strict=True):
        assert r['id']==ref['id']==row['id']
        c=r['pair']
        if not c:continue
        supp=answers[r['id']]
        assert supp['db']==r['db']==ref['db']==row['db']
        assert set(supp['steps'])==set(c['steps'])=={'masked','profile','joint'}
        assert len(c['prefix'])==2 and len(c['probe'])==1 and not c['prior']
        alt={'pair_first':row['hits']['pair_first']}
        for style,key in c['prompts'].items():
            step=supp['steps'][style]; g=gen[key];seen.add(key)
            assert (step['sql'],step['action'],step['tokens'])==(g['sql'],g['action'],[g['request_tokens'],g['output_tokens']])
            q=step['sql']
            new=supp['observed'][q] if q else None
            if q in c['prefix']:assert new==r['observed'][q]
            valid=bool(q and new['label'])
            choice=q if valid else c['initial']
            assert choice==step['choice']
            output=new if valid else r['observed'][choice]
            alt['pair_'+style]=dict(hit=int(output['label']==ref['label']),sql=3+int(bool(q and q not in c['prefix'])),
                                     tokens=sum(r['draft_tokens'])+sum(step['tokens']))
        alt['pair_selective']=alt['pair_'+c['route']]
        row['alt']=alt
    assert seen==set(gen)
    return rows

def analyze_fixed(folder):
    for sign in ('fixed_design.sha256','fixed_outputs.sha256'):
        for line in (HERE/sign).read_text().splitlines():
            h,f=line.split()
            assert sha(HERE.parents[1]/f)==h,f
    summary=[];contrasts=[];diff=[];records=[]
    for panel in ('bird','spider'):
        rows=validate(panel)
        for x in rows:
            if x['agree']:
                records.append(dict(panel=panel,id=x['id'],source=x['source'],db=x['db'],
                    observed_empty=x['agree_empty'],**{m+'_'+a:x[k][a]['hit']
                    for m,k in [('qwen','alt'),('gemma','hits')] for a in PAIRS}))
        for sub in ('agree','agree_empty','agree_nonempty'):
            part=[r for r in rows if r[sub]]
            n=len(part)
            for m,k in [('32B','alt'),('Gemma31B','hits')]:
                group=[dict(db=x['db'],hits=x[k]) for x in part]
                for a in PAIRS:
                    hit=sum(x[k][a]['hit'] for x in part)
                    summary.append(dict(panel=panel,draft='Gemma31B',review=m,subset=sub,arm=a,n=n,hit=hit,
                          accuracy=rate(hit,n),mean_sql=round(sum(x[k][a]['sql'] for x in part)/n,4),
                          mean_tokens=round(sum(x[k][a]['tokens'] for x in part)/n,2)))
                for a,b in PDESIGN:
                    contrasts.append(dict(panel=panel,draft='Gemma31B',review=m,subset=sub,**compare(group,a,b)))
            for a,b in PDESIGN:
                diffs={k:[x[k][a]['hit']-x[k][b]['hit'] for x in part] for k in ('alt','hits')}
                y=[u-v for u,v in zip(diffs['hits'],diffs['alt'],strict=True)]
                diff.append(dict(panel=panel,subset=sub,arm=a,base=b,qwen_net=sum(diffs['alt']),
                        gemma_net=sum(diffs['hits']),qwen_pp=rate(sum(diffs['alt']),n),
                        gemma_pp=rate(sum(diffs['hits']),n),**interval(y,[x['db'] for x in part])))
    for name,r in [('summary',summary),('contrasts',contrasts),('differences',diff),('records',records)]:
        save(folder/f'fixed_{name}.csv',r)
    print('Fixed-prefix pairs',len(records),'paired contrasts',len(contrasts),flush=True)

if __name__=='__main__':analyze_fixed(Path(sys.argv[1]) if len(sys.argv)>1 else HERE/'analysis')
