"""Check the real review strings before deleting their private working copies."""
import sys
from pathlib import Path
from runtime import read,HERE,digest,checksum,packet
def audit(work):
    summary=[]
    for panel in ('spider','bird'):
        for m in ('Gemma31B',):
            src=work/panel/f'review_{m}.jsonl'
            texts={x['id']:x['prompt'] for x in read(src)}
            rows=list(read(HERE/panel/f'prefix_{m}.jsonl.gz'))
            with_detail=counter=active=pair=pairalert=0
            seen=set()
            for r in rows:
                assert not seen.intersection(r['request_hash'])
                for k,v in r['request_hash'].items():assert digest(texts[k])==v
                seen.update(r['request_hash'])
                for key in ('main','pair'):
                    c=r[key]
                    if not c:continue
                    prompts=c['prompts']
                    distinct=prompts['joint']!=prompts['profile']
                    if key=='pair':
                        pair+=1
                        assert len(c['prefix'])==2 and all('returned identical typed row multisets' in texts[k] for k in prompts.values())
                        assert len(c['probe'])==1 and not c['prior']
                        pairalert+=bool(c['signals'])
                    else:
                        with_detail+=distinct
                        active+=bool(c['signals'] and not c['early'])
                    for arm,k in prompts.items():
                        assert all(q[:2400] in texts[k] for q in c['prefix'])
                        if arm=='masked':assert 'observations\nUnavailable.' in texts[k]
                        counter+=1
                    if c['signals']:assert distinct
            assert seen==texts.keys()
            record=dict(panel=panel,model=m,n=len(rows),logical=counter,prompts=len(texts),file_sha=checksum(src),
                        main_different=with_detail,main_active=active,online=pair,online_active=pairalert)
            print(record)
            summary.append(record)
    packet(HERE/'prompt_checks.json',summary)
if __name__=='__main__':audit(Path(sys.argv[1]))
