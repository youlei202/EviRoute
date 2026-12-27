"""One additional Qwen arm on the paid E12 two-execution prefix, without scoring."""
from runtime import (HERE, Path, read, prompt, lines, checksum, digest, packet, json,
                     dbpath, snapshot, closing, b, observe, freeze, ProcessPoolExecutor, sys)

OLD = HERE.parent / 'repair_e12'
PAIR = ('\nEarlier attempts\nTwo distinct queries executed successfully and returned identical typed row '
        'multisets and equal output width. This does not certify correctness. KEEP retains the first query.\n')

def render(item, record):
    pair=record['pair']
    prefix=[dict(sql=q, **record['observed'][q]) for q in pair['prefix']]
    assert len(prefix)==2 and len(pair['probe'])==1 and not pair['prior']
    assert pair['prefix']==list(dict.fromkeys(record['raw']))[:2]
    assert all(e['label'] for e in prefix) and len({(e['label'],e['cols']) for e in prefix})==1
    text=prompt.render(item,dict(prefix=prefix,raw=record['raw']),'').replace('\nEarlier attempt\n',PAIR,1)
    assert 'Additional database observations\nUnavailable.' in text
    assert all(q['sql'][:2400] in text for q in prefix)
    return text

def make(work, panel):
    src=work/panel
    lock=json.loads((HERE/panel/'manifest.json').read_text())
    assert checksum(src/'public.jsonl')==lock['public']
    prompts=[];mapping=[]
    for item,r in zip(read(src/'public.jsonl'),read(OLD/panel/'prefix_32B.jsonl.gz'),strict=True):
        assert (item['id'],item['db'])==(r['id'],r['db']) and r['agree']==bool(r['pair'])
        if not r['pair']:continue
        text=render(item,r)
        match=next((k for k,key in r['pair']['prompts'].items() if r['request_hash'][key]==digest(text)),None)
        if not match:prompts.append(dict(id=r['id'],prompt=text))
        mapping.append(dict(id=r['id'],prompt_sha=digest(text),reuse=match))
    sha=lines(src/'mask_32B.jsonl',prompts)
    packet(HERE/panel/'qwen_masks.json',dict(file_sha=sha,mapping=mapping))
    print(panel,len(mapping),'eligible;',len(prompts),'distinct new prompts',flush=True)

def job(args):
    work,panel,db,group=args
    results=[]
    with closing(snapshot(dbpath(work,panel,db))) as cx:
        for item,record,gen,match in group:
            assert item['db']==db and item['id']==record['id']
            pair=record['pair']
            q=gen['sql'] if not match else pair['steps'][match]['sql']
            seen=record['observed']
            answer=seen[q] if q in seen else (observe(cx,b.visible(item['schema']),q)[0] if q else None)
            choice=q if answer and answer['label'] else pair['initial']
            if match:
                step=pair['steps'][match]
                assert choice==step['choice']
            else:
                step=dict(sql=q,action=gen['action'],tokens=[gen['request_tokens'],gen['output_tokens']],
                          choice=choice,guard=None,guarded=choice)
            assert pair['initial']==pair['prefix'][0] and 3+int(bool(q and q not in pair['prefix']))<=4
            results.append(dict(id=item['id'],db=db,step=step,observed=answer))
    return results

def finish(work, panel):
    folder=HERE/panel
    base=folder/'generation'/f'{panel}mask_32B_0'
    info=json.loads(base.with_suffix('.json').read_text())
    frozen=json.loads((folder/'qwen_masks.json').read_text())
    assert info['input_sha']==frozen['file_sha']==checksum(work/panel/'mask_32B.jsonl')
    assert info['output_sha']==checksum(base.with_suffix('.jsonl'))
    assert info['code_sha']==checksum(HERE/'qwen_infer.py')==checksum(OLD/'infer.py')
    assert info['prompt_sha']==checksum(HERE.parent/'repair_e11c/prompt.py')
    assert (info['temperature'],info['thinking'],info['limit'],info['model'])==(0,1536,3072,'32B')
    g={x['id']:x for x in read(base.with_suffix('.jsonl'))}
    idx={x['id']:x for x in frozen['mapping']}
    assert len(g)==info['count'] and set(g)=={i for i,x in idx.items() if not x['reuse']}
    groups={}
    for item,r in zip(read(work/panel/'public.jsonl'),read(OLD/panel/'decisions_32B.jsonl.gz'),strict=True):
        i=item['id']
        assert r['id']==i and r['agree']==(i in idx)
        if i not in idx:continue
        assert digest(render(item,r))==idx[i]['prompt_sha']
        groups.setdefault(item['db'],[]).append((item,r,g.get(i),idx[i]['reuse']))
    jobs=[(work,panel,d,rows[k:k+6]) for k in range(0,max(map(len,groups.values())),6)
          for d,rows in groups.items() if k<len(rows)]
    with ProcessPoolExecutor(8) as pool:
        out=[r for group in pool.map(job,jobs) for r in group]
    out.sort(key=lambda t:t['id'])
    assert [x['id'] for x in out]==sorted(idx)
    freeze(folder/'qwen_masked.jsonl.gz',out)
    print(panel,len(out),'masked decisions locked',flush=True)

if __name__=='__main__':
    for p in ('spider','bird'):
        {'make':make,'finish':finish}[sys.argv[2]](Path(sys.argv[1]),p)
