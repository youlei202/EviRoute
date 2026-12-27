"""Refuse incomplete runs. Record the identities of all new predictions before scoring."""
from receipts import ROOT,GROUPS,check,sha,mappings,generation,read
from collections import Counter
import os

def seal():
    assert os.environ.get('PYTHONHASHSEED')=='0'
    for k in ('protocol','prompts','inputs','exec','analysis','dimensions'):
        check(ROOT/(k+'.sha256'))
    dest=ROOT/'predictions.sha256'
    files=[]
    total=Counter()
    for p,m in GROUPS:
        maps,info,wanted=mappings(p,m)
        gen=generation(p,m,info,wanted)
        total.update(info['by_arm'])
        file=ROOT/'decisions'/f'{p}_{m}.jsonl.gz'
        assert [(x['id'],x['db']) for x in read(file)]==[(x['id'],x['db']) for x in maps]
        files.append(file)
        for i in range(1 if m=='32B' else 4):
            files.extend(ROOT/'generation'/f'{p}test_{m}_{i}.{ext}' for ext in ('json','jsonl'))
        print(p,m,len(gen),dict(Counter(x['action'] for x in gen.values())))
    assert total==Counter(Q=10046,B=567,R=1610)
    assert len(files)==24
    body=''.join(f'{sha(path)}  {path.relative_to(ROOT.parents[1])}\n' for path in sorted(files))
    if dest.exists():assert dest.read_text()==body
    else:dest.write_text(body)
    print('Locked',sum(total.values()),'GPU outputs',total)
if __name__=='__main__':seal()
