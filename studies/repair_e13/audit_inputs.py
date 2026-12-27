"""Audit exactly which parts of each review can differ. Nothing here requests references."""
from runtime import HERE, read, digest, checksum, Path, sys, json, packet, prompt
from qwen_mask import PAIR, OLD

def audit(work, oldwork, panel):
    public=list(read(work/panel/'public.jsonl'))
    results=[]
    for src,m in [(HERE,'Gemma31B'),(OLD,'32B')]:
        texts=(work if m=='Gemma31B' else oldwork)/panel/f'review_{m}.jsonl'
        check=next(r for r in json.loads((src/'prompt_checks.json').read_text()) if (r['panel'],r['model'])==(panel,m))
        assert check['file_sha']==checksum(texts)
        prompts={x['id']:x['prompt'] for x in read(texts)}
        if m=='32B':
            masks={x['id']:x['prompt'] for x in read(work/panel/'mask_32B.jsonl')}
        totals=dict(main=0,pair=0,pair_sample_visible=0,pair_joint_extra=0)
        for rec,item in zip(read(src/panel/f'prefix_{m}.jsonl.gz'),public,strict=True):
            i=item['id']
            assert i==rec['id'] and item['db']==rec['db']
            for name in ('pair','main'):
                mode=rec[name]
                if not mode:continue
                prefix=[dict(sql=q,**rec['observed'][q]) for q in mode['prefix']]
                expected=prompt.render(item,dict(prefix=prefix,raw=rec['raw']),'')
                if name=='pair':
                    expected=expected.replace('\nEarlier attempt\n',PAIR,1)
                before,after=expected.split('\nUnavailable.\n',1)
                texts_for={}
                for arm,k in mode['prompts'].items():
                    s=prompts[k];texts_for[arm]=s
                    assert digest(s)==rec['request_hash'][k]
                    assert s.startswith(before+'\n') and s.endswith('\n'+after)
                if name=='pair' and m=='32B':texts_for['masked']=masks[i]
                assert texts_for['masked']==expected
                assert set(texts_for)=={'masked','profile','joint'}
                totals[name]+=1
                if name=='pair':
                    totals['pair_sample_visible']+=int(texts_for['profile']!=expected)
                    totals['pair_joint_extra']+=int(texts_for['profile']!=texts_for['joint'])
        results.append(dict(panel=panel,model=m,**totals))
    return results

if __name__=='__main__':
    data=[x for panel in ('bird','spider') for x in audit(Path(sys.argv[1]),Path(sys.argv[2]),panel)]
    packet(HERE/'prompt_alignment.json',data)
    print(data)
