"""Generate and freeze blinded review inputs. Scoring is a separate process."""
from contextlib import closing
from concurrent.futures import ProcessPoolExecutor
from collections import Counter
import gzip, time, sys, os, json
from pathlib import Path
from panels import HERE, lines, checksum, digest, snapshot, dbpath, packet
sys.path.insert(0,str(HERE.parent/'repair_e11c'))
from shared import load_bench
b=load_bench('bird')
import visible, selection, remedy, prompt, routing, investigate, preserve

def read(path):
    with (gzip.open(path,'rt') if path.suffix=='.gz' else path.open()) as f:
        yield from map(json.loads,f)

def freeze(path,items):
    body=''.join(json.dumps(x,separators=(',',':'),ensure_ascii=False)+'\n' for x in items)
    data=gzip.compress(body.encode(),mtime=0)
    if path.exists():assert gzip.decompress(path.read_bytes())==body.encode()
    else:path.write_bytes(data)
    return checksum(path)

def generated(panel,m,stage,keys,sha):
    out={}
    folder=HERE/panel/'generation'
    assert m=='Gemma31B'
    n=4
    for j in range(n):
        base=folder/f'{panel}{stage}_{m}_{j}'
        path=base.with_suffix('.jsonl')
        meta=json.loads(base.with_suffix('.json').read_text())
        assert (meta['input_sha'],meta['output_sha'],meta['shards'],meta['shard'],meta['model'])==(sha,checksum(path),n,j,m)
        assert meta['code_sha']==checksum(HERE/'infer.py')
        assert meta['prompt_sha']==checksum(HERE.parent/'repair_e11c/prompt.py')
        assert meta['temperature']==0 and meta['thinking']==(0 if stage=='draft' else 1536)
        chunk=list(read(path))
        assert meta['count']==len(chunk)==len(keys[j::n])
        assert {x['id'] for x in chunk}==set(keys[j::n])
        for x in chunk:
            assert x['id'] not in out
            out[x['id']]=x
    assert len(out)==len(keys)
    return out

def probe(cx, schema, sql):
    meter=b.Meter(cx)
    log={}
    ans=b.probe.probe(meter,schema,sql,log)
    # Keep only charges and fingerprints in the shared records.
    return ans,dict(ticks=meter.ticks,rows=meter.fetched,sql_sha=digest(sql),digest=log['digest'],failed=log['failed'])

def observe(cx,allowed,sql):
    info,table=b.actually_run(cx,sql,allowed)
    return dict(info,order=b.order_hash(table)),table

def build(cx,item,draft,m,priv):
    i=item['id'];q=item['question'];schema=item['schema'];allowed=b.visible(schema)
    raw=draft['sql']
    cache={};paid=[];book={};texts={}
    def first_probe(sql):
        rows,log=probe(cx,schema,sql)
        paid.append(log)
        return rows
    def issue(sql):
        if sql not in cache:cache[sql]=observe(cx,allowed,sql)
        return cache[sql][0]
    def receipt(sql):
        got=issue(sql)
        return dict(sql=sql,**{k:got[k] for k in ('rows','cols','failure','ticks')})
    # Execute only through the first success. A separate raw census never enters this review.
    seq,tags=remedy.propose(q,schema,list(raw),None,first_probe)
    prefix=[]
    for sql in dict.fromkeys(seq):
        prefix.append(receipt(sql))
        if not prefix[-1]['failure']:break
    assert len(paid)<=1 and len(paid)+len(prefix)<=3
    def condition(name,pre,oldcost,arms):
        context=dict(prefix=pre,raw=raw)
        probes=[];details={};signals=[];checks=[]
        if len(pre)+len(oldcost)<=2:
            sql,plan=investigate.request(item,context)
            fetched,p=probe(cx,schema,sql)
            probes.append(p)
            if fetched is not None:
                signals=routing.alerts(plan,fetched,q)
                details=investigate.report(plan,fetched,q)
                checks=[len(x) for x in plan]
        prompts={}
        for arm in arms:
            text=prompt.render(item,context,details.get(arm,''))
            if name=='pair':
                text=text.replace('\nEarlier attempt\n',
                    '\nEarlier attempts\nTwo distinct queries executed successfully and returned identical typed row multisets and equal output width. This does not certify correctness. KEEP retains the first query.\n',1)
            token=f'{i}-{name}-{arm}'
            if text not in book:
                book[text]=token
                texts[token]=text
            prompts[arm]=book[text]
        incumbent=pre[-1]['sql'] if pre and not pre[-1]['failure'] else None
        if name=='pair':incumbent=pre[0]['sql']
        return dict(prefix=[r['sql'] for r in pre],prior=oldcost,probe=probes,signals=signals,checks=checks,
                    prompts=prompts,initial=incumbent)
    main=condition('main',prefix,paid,('masked','profile','joint'))
    main['early']=preserve.protect(q,prefix,tags,seq)
    distinct=list(dict.fromkeys(raw))
    raw_results=[issue(sql) for sql in distinct]
    same=(len(distinct)>=2 and raw_results[0]['label'] is not None and
          (raw_results[0]['label'],raw_results[0]['cols'])==(raw_results[1]['label'],raw_results[1]['cols']))
    pair=None
    if same and m=='Gemma31B':
        pair=condition('pair',[receipt(s) for s in distinct[:2]],[],('profile','joint','masked'))
    vals=[issue(x)['label'] for x in raw]
    tables=[cache[x][1] for x in raw if cache[x][1] is not None]
    weights=visible.scores(tables,'canonical')
    selectors={}
    for rule in selection.RULES:
        choices,cost=selection.choose(rule,raw,vals,weights)
        selectors[rule]=[choices[0] if choices else None,cost]
    record=dict(id=i,db=item['db'],raw=raw,draft_action=draft['action'],draft_tokens=[draft['request_tokens'],draft['output_tokens']],
                seq=seq,tags=tags,main=main,pair=pair,agree=same,selectors=selectors,weights=weights,
                request_hash={k:digest(x) for k,x in texts.items()},observed={s:t[0] for s,t in cache.items()})
    b.store(priv/f'{i}.gz',{s:(None if t[1] is None else t[1][0]) for s,t in cache.items() if s in raw})
    return record,[dict(id=k,prompt=s) for k,s in texts.items()]

def finish(cx,item,r,generation):
    """The selected arm is decided from the probe before reading any reference."""
    info=r['observed']
    active=set(info)
    allowed=b.visible(item['schema'])
    for name in ('main','pair'):
        c=r[name]
        if not c:continue
        pre=[dict(sql=sql,**info[sql]) for sql in c['prefix']]
        c['route']='joint' if c['signals'] else 'profile'
        c['steps']={}
        for arm,key in c['prompts'].items():
            gen=generation[key]
            sql=gen['sql']
            decision=None
            if name=='main':decision=preserve.protect(item['question'],pre,r['tags'],r['seq'],sql)
            if sql and sql not in info:info[sql]=observe(cx,allowed,sql)[0]
            accepted=bool(sql and info[sql]['label'] is not None)
            choice=sql if accepted else c['initial']
            step=dict(sql=sql,action=gen['action'],tokens=[gen['request_tokens'],gen['output_tokens']],
                      choice=choice,guard=decision,guarded=c['initial'] if decision else choice)
            c['steps'][arm]=step
            assert len(set(c['prefix']+([sql] if sql else [])))+len(c['probe'])+len(c['prior'])<=4
    return r

def job(arg):
    work,panel,model,mode,db,group=arg
    result=[]
    with closing(snapshot(dbpath(work,panel,db))) as cx:
        for item,record,gen in group:
            assert item['db']==db and set(item)=={'db','question','schema','id'}
            if mode=='make':result.append(build(cx,item,record,model,work/panel/('cells_'+model)))
            else:result.append(finish(cx,item,record,gen))
    return result

def run(work,panel,m,mode,workers):
    assert os.environ.get('PYTHONHASHSEED')=='0'
    src=work/panel
    dest=HERE/panel
    lock=json.loads((dest/'manifest.json').read_text())
    assert checksum(src/'public.jsonl')==lock['public']
    items=list(read(src/'public.jsonl'))
    assert [r['id'] for r in items]==list(range(lock['n']))
    for db,x in lock['databases'].items():assert dbpath(work,panel,db).stat().st_size==x['size']
    requests=src/f'review_{m}.jsonl'
    prepared=dest/f'prefix_{m}.jsonl.gz'
    if mode=='make':
        (src/('cells_'+m)).mkdir(exist_ok=True)
        rec=generated(panel,m,'draft',list(range(len(items))),lock['draft'])
        gen={}
    else:
        assert mode=='finish'
        rec={r['id']:r for r in read(prepared)}
        keys=[key for r in rec.values() for key in r['request_hash']]
        gen=generated(panel,m,'review',keys,checksum(requests))
    groups={}
    for item in items:
        r=rec[item['id']]
        prompts={k:gen[k] for k in r.get('request_hash',{})}
        groups.setdefault(item['db'],[]).append((item,r,prompts))
    jobs=[(work,panel,m,mode,db,g[pos:pos+4]) for pos in range(0,max(map(len,groups.values())),4)
          for db,g in groups.items() if pos<len(g)]
    t=time.monotonic()
    with ProcessPoolExecutor(workers) as pool:
        out=[r for group in pool.map(job,jobs) for r in group]
    assert len(out)==len(items)
    if mode=='make':
        out.sort(key=lambda t:t[0]['id'])
        freeze(prepared,[x for x,y in out])
        prompts=[z for _,v in out for z in v]
        lines(requests,prompts)
        print('review prompts',len(prompts),'visible agreement',sum(x['agree'] for x,y in out),flush=True)
    else:
        out.sort(key=lambda r:r['id'])
        freeze(dest/f'decisions_{m}.jsonl.gz',out)
    print(mode,panel,m,len(out),round(time.monotonic()-t,1),flush=True)
if __name__=='__main__':run(Path(sys.argv[1]),*sys.argv[2:5],int(sys.argv[5]))
