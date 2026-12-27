"""Form a pair from the grounded SQL and one locally observed alternate binding."""
import argparse,collections,copy,itertools,json,sys,re,hashlib,gzip
from pathlib import Path
from sqlglot import parse_one,exp
from sqlglot.errors import SqlglotError
from observations import sha
ROOT=Path(__file__).resolve().parent
def read(file):
    with file.open() as f:yield from map(json.loads,f)
def decode(answer):
    if answer['limit']:return []
    try:
        cleaned=re.sub('^\x60\x60\x60(?:json)?|\x60\x60\x60$','',answer['text'].strip(),flags=re.I).strip()
        arr=json.loads(cleaned)['queries']
        if isinstance(arr,list) and len(arr) in (1,2) and all(isinstance(q,str) and q.strip() for q in arr):
            return list(dict.fromkeys(q.strip() for q in arr))
    except (ValueError,TypeError,KeyError):pass
    return []
def fork(sql,pairs):
    """Substitute only resolved column nodes, and never constants, aliases or table names."""
    try:tree=parse_one(sql,read='sqlite')
    except (SqlglotError,ValueError,TypeError,RecursionError):return None
    if not isinstance(tree,exp.Select):return None
    tables={t.name.casefold() for t in tree.find_all(exp.Table)}
    for t,a,b in pairs:
        if t not in tables:continue
        refs={a:[],b:[]}
        for c in tree.find_all(exp.Column):
            name=c.name.casefold()
            if name not in refs:continue
            local=c.find_ancestor(exp.Select)
            if not local:continue
            sources=[local.args.get('from_'),*local.args.get('joins',[])]
            aliases={s.this.alias_or_name.casefold():s.this.name.casefold() for s in sources if s and isinstance(s.this,exp.Table)}
            if c.table and aliases.get(c.table.casefold())!=t:continue
            if not c.table and t not in aliases.values():continue
            refs[name].append(c)
        if bool(refs[a])==bool(refs[b]):continue
        src,dest=(a,b) if refs[a] else (b,a)
        for c in refs[src]:
            c.set('this',exp.to_identifier(dest,quoted=True))
        try:return tree.sql(dialect='sqlite',comments=False)
        except (SqlglotError,RecursionError,ValueError):return None
    return None

def generate(answer,raw,arm,profile):
    qs=decode(answer)
    if not qs:return (raw[:2] if arm in ('blind','revise') else []),'fallback'
    if arm not in ('revise','ground'):return qs,'direct'
    other=fork(qs[0],profile['pairs'])
    if other:return [qs[0],other],'fork'
    return qs,'direct'
def prune(qs,operation):
    # Discard alternatives under the short budget. This is a risk-bearing choice, never a proof.
    if operation=='deduplication' or any(re.search(r'\b(limit|offset|over|random|recursive|pragma|rowid|current_time|current_date|current_timestamp)\b',s,re.I) for s in qs):
        return qs[:1]
    return qs

def finalize(args):
    folder=ROOT/(args.split+'_'+args.model)
    out=args.out;out.mkdir(exist_ok=True,parents=True)
    spec=args.batch
    prompts={x['key']:x['prompt'] for x in read(spec/(args.model+'.jsonl'))}
    assert all(sha(s)==k for k,s in prompts.items())
    answers={}
    for s in (0,1):
        m=json.loads((folder/f'meta-{s}.json').read_text())
        assert m['code_sha']==hashlib.sha256((ROOT/'gen.py').read_bytes()).hexdigest()
        assert m['prompts_sha']==hashlib.sha256((spec/(args.model+'.jsonl')).read_bytes()).hexdigest()
        assert m['model']=='model'+args.model and m['gpu']=='NVIDIA B200'
        for a in read(folder/f'output-{s}.jsonl'):
            assert a['key'] not in answers
            answers[a['key']]=a
    assert set(answers)==set(prompts)
    if args.split=='dev':path=ROOT.parent/'quality_b200'/('' if args.model=='8B' else 'q32')
    else:path=ROOT/args.model
    originals={x['id']:x for s in (0,1) for x in read(path/f'output-{s}.jsonl')}
    obs={(x['id'],x['repair']):x for x in read(spec/'observation.jsonl')}
    variants=collections.defaultdict(list)
    summary=collections.defaultdict(collections.Counter)
    for record in read(spec/(args.model+'-keys.jsonl')):
        i,r,arm=record['id'],record['repair'],record['arm']
        answer=answers[record['key']];original=originals[i]
        e=obs[i,r]
        qs,tag=generate(answer,original['queries'],arm,e['profile'])
        extra=int(arm in ('ground','revise'))
        second=arm in ('blind','revise')
        options={arm:qs}
        if extra:options={arm:prune(qs,r),arm+'_pair':qs}
        for name,queries in options.items():
            variants[name].append(dict(id=i,repair=r,queries=queries,extra=extra,probe=e['probe'] if extra else {},key=record['key'],action=tag))
            c=summary[name]
            c.update(n=1,probes=extra,tables=len({x[0] for x in e['probe']['reads']}) if extra else 0,
                     fields=len(e['probe']['reads']) if extra else 0,rows=e['probe']['rows'] if extra else 0,
                     failed_probe=int(extra and e['probe']['failed']),llm=2 if second else 1,
                     input_tokens=answer['prompt_n']+(original['prompt_n'] if second else 0),
                     output_tokens=answer['output_n']+(original['output_n'] if second else 0),
                     truncated=int(answer['limit']),pruned=int(qs!=queries),**{tag:1})
    for arm,records in variants.items():
        with gzip.GzipFile(str(out/(arm+'.jsonl.gz')),'wb',mtime=0) as f:
            for x in records:f.write((json.dumps(x,ensure_ascii=False,separators=(',',':'))+'\n').encode())
    (out/'stats.json').write_text(json.dumps(summary,indent=2,sort_keys=True)+'\n')
    print(args.model,args.split,'distinct generations',len(answers),'truncated',sum(a['limit'] for a in answers.values()))
    print('variants',list(variants))
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('batch',type=Path);p.add_argument('split',choices=['dev','test'])
    p.add_argument('model',choices=['8B','32B']);p.add_argument('out',type=Path)
    finalize(p.parse_args())
