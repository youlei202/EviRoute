"""Check that the ablated planner cannot see the candidate through other inputs."""
from collections import Counter,defaultdict
from pathlib import Path
import sys,json
from receipts import ROOT,OLD,PREV,GROUPS,PANELS,mappings,read,sha,old,digest,meta

def identity():
    per_q=defaultdict(set)
    physical=Counter()
    for panel,m in GROUPS:
        maps,info,wanted=mappings(panel,m)
        for x in maps:
            for task in ('main','pair'):
                if task not in x or not x[task]['logs']:continue
                q=x[task]['logs']['Q']
                per_q[panel,x['id']].add((q['sql_sha'],q['digest'],x[task]['chars']['Q']))
                physical[panel,x['id']]+=1
    assert all(len(variants)==1 for variants in per_q.values())
    return {p:dict(unique=sum(s==p for s,i in per_q),multiple=sum(s==p and n>=2 for (s,i),n in physical.items()),
                   requests=sum(n for (s,i),n in physical.items() if s==p)) for p in PANELS}

def private_check(work):
    # Rebuild C from each frozen prefix. Check the actual Q and B texts that were sent, including
    # every byte outside of the observations block, without saving any of that private content.
    sys.path.insert(0,str(ROOT))
    import importlib.util
    spec=importlib.util.spec_from_file_location('planning',ROOT/'prepare.py')
    plans=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plans)
    counts=Counter()
    bodies={}
    for panel,m in GROUPS:
        public=work/panel/'public.jsonl'
        assert sha(public)==meta(OLD/panel/'manifest.json')['public']
        maps,info,wanted=mappings(panel,m)
        new_file=work/f'{panel}test_{m}.jsonl'
        assert sha(new_file)==info['file_sha']
        inputs={x['id']:x['prompt'] for x in read(new_file)}
        assert {k:digest(x) for k,x in inputs.items()}==wanted
        # Independently recompose each C without calling a model. Build also verifies
        # equality with the old hash and checks the contents of the B / Q plans.
        grouped=defaultdict(list)
        for item,paid in zip(read(public),read(old(m)/panel/f'prefix_{m}.jsonl.gz'),strict=True):
            grouped[item['db']].append((item,paid))
        for db,items in grouped.items():
            for record,req in plans.job((work,panel,m,db,items)):
                assert record==maps[record['id']]
                for row in req:
                    assert inputs[row['id']]==row['prompt']
                    counts['rerendered']+=1
                counts['matched_C']+=1+int('pair' in record)
    return dict(counts)

if __name__=='__main__':
    print(identity(),flush=True)
    result=private_check(Path(sys.argv[1]))
    print(result,flush=True)
    assert result=={'rerendered':12223,'matched_C':13111}
