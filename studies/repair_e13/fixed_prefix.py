"""Blind supplemental control: Qwen reviews the exact input seen by Gemma."""
from runtime import (HERE, Path, read, prompt, lines, checksum, digest, packet, json,
                     dbpath, snapshot, closing, b, observe, freeze, ProcessPoolExecutor, sys)

def make(work,panel):
    original=work/panel/'review_Gemma31B.jsonl'
    checks=json.loads((HERE/'prompt_checks.json').read_text())
    assert checksum(original)==next(x['file_sha'] for x in checks if x['panel']==panel)
    text={x['id']:x['prompt'] for x in read(original)}
    inputs={}
    for r in read(HERE/panel/'prefix_Gemma31B.jsonl.gz'):
        c=r['pair']
        if not c:continue
        for arm,key in c['prompts'].items():
            assert digest(text[key])==r['request_hash'][key] and 'returned identical typed row multisets' in text[key]
            if arm=='masked':assert 'observations\nUnavailable.' in text[key]
            inputs[key]=text[key]
    h=lines(work/panel/'same_32B.jsonl',[dict(id=k,prompt=s) for k,s in inputs.items()])
    packet(HERE/'fixed'/f'{panel}_inputs.json',dict(file_sha=h,prompts=len(inputs),source_sha=checksum(original)))
    print(panel,len(inputs),h,flush=True)

def job(args):
    work,panel,db,group=args
    results=[]
    with closing(snapshot(dbpath(work,panel,db))) as cx:
        for item,record,gen in group:
            assert item['db']==db and item['id']==record['id']
            pair=record['pair']
            observed={};steps={}
            for arm,key in pair['prompts'].items():
                output=gen[key];q=output['sql']
                if q and q not in observed:
                    if q in record['observed']:observed[q]=record['observed'][q]
                    else:observed[q]=observe(cx,b.visible(item['schema']),q)[0]
                choice=q if q and observed[q]['label'] else pair['initial']
                assert pair['initial']==pair['prefix'][0] and 3+int(bool(q and q not in pair['prefix']))<=4
                steps[arm]=dict(sql=q,action=output['action'],tokens=[output['request_tokens'],output['output_tokens']],
                                choice=choice,guard=None,guarded=choice)
            results.append(dict(id=item['id'],db=db,steps=steps,observed=observed))
    return results

def finish(work, panel):
    folder=HERE/'fixed'
    base=folder/f'{panel}same_32B_0'
    info=json.loads(base.with_suffix('.json').read_text())
    frozen=json.loads((folder/f'{panel}_inputs.json').read_text())
    assert info['input_sha']==frozen['file_sha']==checksum(work/panel/'same_32B.jsonl')
    assert info['output_sha']==checksum(base.with_suffix('.jsonl'))
    assert info['code_sha']==checksum(HERE/'qwen_infer.py')
    assert info['prompt_sha']==checksum(HERE.parent/'repair_e11c/prompt.py')
    assert (info['temperature'],info['thinking'],info['limit'],info['model'])==(0,1536,3072,'32B')
    g={x['id']:x for x in read(base.with_suffix('.jsonl'))}
    assert len(g)==info['count']==frozen['prompts']
    groups={};seen=set()
    for item,r in zip(read(work/panel/'public.jsonl'),read(HERE/panel/'prefix_Gemma31B.jsonl.gz'),strict=True):
        assert r['id']==item['id']
        if not r['pair']:continue
        tokens=set(r['pair']['prompts'].values())
        seen.update(tokens)
        groups.setdefault(item['db'],[]).append((item,r,{k:g[k] for k in tokens}))
    assert seen==set(g)
    jobs=[(work,panel,d,rows[k:k+6]) for k in range(0,max(map(len,groups.values())),6)
          for d,rows in groups.items() if k<len(rows)]
    with ProcessPoolExecutor(8) as pool:
        out=[r for group in pool.map(job,jobs) for r in group]
    out.sort(key=lambda t:t['id'])
    assert len(out)==sum(map(len,groups.values()))
    freeze(folder/f'{panel}_qwen.jsonl.gz',out)
    print(panel,len(out),'Qwen-on-Gemma decisions frozen',flush=True)

if __name__=='__main__':
    for p in ('spider','bird'):
        {'make':make,'finish':finish}[sys.argv[2]](Path(sys.argv[1]),p)
