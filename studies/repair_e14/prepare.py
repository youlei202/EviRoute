"""One ablation of E13. Generate review requests before scoring. No references are read."""
from collections import Counter
import json, os, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
OLD=ROOT.parent/'repair_e13'
PREV=ROOT.parent/'repair_e12'
sys.path.insert(0,str(OLD))
from runtime import (snapshot, dbpath, probe, prompt, read, digest, checksum, freeze, packet, lines,
                     closing, ProcessPoolExecutor, investigate as inv)
from qwen_mask import PAIR

def source(model):
    assert model in ('Gemma31B','32B')
    return OLD if model=='Gemma31B' else PREV

def control(panel,m,i,k):
    return int(digest(f'e14-replay|{panel}|{m}|{i}|{k}')[:8],16)%8==0

def sample_only(item,paid):
    # The first |plan| subqueries in E11C return samples. Skip value and join checks in BOTH arms.
    sql,(plan,tests,paths)=inv.request(item,paid)
    parts=sql.split(' UNION ALL ')
    assert len(parts)==len(plan)+len(tests)+len(paths)
    assert all(x.startswith("SELECT 'p',") for x in parts[:len(plan)])
    return ' UNION ALL '.join(parts[:len(plan)]),plan

def question_order(names,question):
    # Same stable scoring as targets([],names,question), before applying the table and column caps.
    asked=inv.tokens(question)
    def score(c):
        return 4*len(inv.tokens(c)&asked)+int(c.casefold().endswith(('id','key','code','name')))
    def key(t):
        return -sum(sorted((score(c) for c in names[t]),reverse=True)[:4])-5*len(inv.tokens(t)&asked)
    return [(t,sorted(names[t],key=lambda c:-score(c))) for t in sorted(names,key=key)]

def reorder(plan,rows,order):
    """Keep actual C values and their sample rows. Only permute fields and tables."""
    old={t:(i,cs) for i,(t,cs) in enumerate(plan)}
    new=[(t,[c for c in cs if c in old[t][1]]) for t,cs in order if t in old]
    assert len(new)==len(old)==len(plan)
    converted={}
    for j,(t,cs) in enumerate(new):
        i,orig=old[t]
        assert len(orig)==len(cs)
        converted[i]=(j,[orig.index(c) for c in cs])
    out=[]
    for tag,i,data in rows:
        assert tag=='p'
        j,indices=converted[i]
        vals=json.loads(data)
        out.append((tag,j,json.dumps([vals[n] for n in indices],ensure_ascii=False)))
    return new,out

def fields(plan):
    return {(t,c) for t,cs in plan for c in cs}

def render(item,paid,k,body):
    out=prompt.render(item,paid,body)
    if k=='pair':out=out.replace('\nEarlier attempt\n',PAIR,1)
    return out

def report(plan,rows,item):
    return inv.report((plan,[],[]),rows,item['question'])['profile']

def build(cx,panel,m,item,r):
    i=item['id']
    assert item['db']==r['db'] and i==r['id'] and set(item)=={'db','question','schema','id'}
    record=dict(id=i,db=r['db'])
    schema=item['schema']
    order=question_order(inv.schema_of(schema),item['question'])
    empty=dict(prefix=[],raw=[])
    qsql,qplan=sample_only(item,empty)
    assert [(t,cs[:inv.WIDTH]) for t,cs in order[:inv.TABLES]]==qplan
    cache={}; requests=[]
    def fetch(s):
        if s not in cache:cache[s]=probe(cx,schema,s)
        rows,log=cache[s]
        assert rows is not None and not log['failed'],(panel,m,i,log)
        return rows,log
    for k in ('main','pair'):
        c=r[k]
        if not c:continue
        paid=dict(prefix=[dict(sql=s,**r['observed'][s]) for s in c['prefix']],raw=r['raw'])
        assert len(c['probe'])==int(len(c['prefix'])+len(c['prior'])<=2)
        bodies={'C':'','Q':'','B':''}
        logs={}; sizes={};kind='no_probe'
        if c['probe']:
            csql,cplan=sample_only(item,paid)
            crows,logs['C']=fetch(csql)
            qrows,logs['Q']=fetch(qsql)
            bplan,brows=reorder(cplan,crows,order)
            assert fields(bplan)==fields(cplan)
            kind='set' if fields(cplan)!=fields(qplan) else 'order' if cplan!=qplan else 'same'
            sizes=dict(c=len(fields(cplan)),q=len(fields(qplan)),both=len(fields(cplan)&fields(qplan)))
            for key,plan,rows in [('C',cplan,crows),('B',bplan,brows),('Q',qplan,qrows)]:
                bodies[key]=report(plan,rows,item)
            if kind!='set':assert bodies['B']==bodies['Q'],(m,panel,i,k,'same field set, different data')
            if kind=='same':assert bodies['C']==bodies['Q']
        text={a:render(item,paid,k,s) for a,s in bodies.items()}
        before,after=render(item,paid,k,'').split('\nUnavailable.\n',1)
        assert all(t.startswith(before+'\n') and t.endswith('\n'+after) for t in text.values())
        assert digest(text['C'])==r['request_hash'][c['prompts']['profile']],(panel,m,i,k,'C replay failed')
        ids={'C':'frozen'}
        seen={text['C']:'frozen'}
        for arm in ('Q','B'):
            t=text[arm]
            if t not in seen:
                tok=f'{i}-{k}-{arm}'
                seen[t]=tok
                requests.append(dict(id=tok,prompt=t))
            ids[arm]=seen[t]
        if control(panel,m,i,k):
            ids['R']=f'{i}-{k}-R'
            requests.append(dict(id=ids['R'],prompt=text['C']))
        record[k]=dict(kind=kind,sizes=sizes,logs=logs,ids=ids,hashes={a:digest(t) for a,t in text.items()},
                      chars={a:len(t) for a,t in bodies.items()},envelope=digest(before+'\n\n'+after))
    return record,requests

def job(arg):
    work,panel,m,db,data=arg
    with closing(snapshot(dbpath(work,panel,db))) as cx:
        return [build(cx,panel,m,item,r) for item,r in data]

def make(work,panel,m,n):
    assert os.environ.get('PYTHONHASHSEED')=='0'
    lock=json.loads((OLD/panel/'manifest.json').read_text())
    src=work/panel/'public.jsonl'
    assert checksum(src)==lock['public']
    pre=source(m)/panel/f'prefix_{m}.jsonl.gz'
    groups={}
    for item,r in zip(read(src),read(pre),strict=True):
        groups.setdefault(item['db'],[]).append((item,r))
    assert set(groups)==set(lock['databases']) and not set(groups)&set(lock['reserved'])
    jobs=[(work,panel,m,db,group[p:p+12]) for p in range(0,max(map(len,groups.values())),12)
          for db,group in groups.items() if p<len(group)]
    with ProcessPoolExecutor(n) as pool:
        out=[z for t in pool.map(job,jobs) for z in t]
    out.sort(key=lambda t:t[0]['id'])
    assert [r['id'] for r,req in out]==list(range(lock['n']))
    requests=[t for r,req in out for t in req]
    assert len({x['id'] for x in requests})==len(requests)
    stage=f'{panel}test_{m}'
    sha=lines(work/(stage+'.jsonl'),requests)
    path=ROOT/'inputs'/stage
    ph=freeze(path.with_suffix('.jsonl.gz'),[r for r,req in out])
    counts=Counter(x['id'].rsplit('-',1)[1] for x in requests)
    z=dict(model=m,panel=panel,n=len(out),prefix_sha=checksum(pre),file_sha=sha,mapping_sha=ph,
           requests=len(requests),by_arm=dict(counts),paired=sum('pair' in r for r,req in out))
    packet(path.with_suffix('.json'),z)
    print(z,flush=True)
if __name__=='__main__':make(Path(sys.argv[1]),sys.argv[2],sys.argv[3],int(sys.argv[4]))
