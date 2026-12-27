"""Audit exact overlaps against past workloads without disclosing any question text."""
import collections, json, re, sys, unicodedata
from pathlib import Path
from panels import HERE, draw, checksum, packet

def norm(s):
    return ''.join(c for c in unicodedata.normalize('NFKC',s).casefold() if c.isalnum())

def key(d,qs,dbs):
    return dict(names={v.casefold() for v in d},questions={norm(v) for v in qs},images=set(dbs))

def audit(work,e11,ambiqt):
    groups={}
    old=json.loads((ambiqt/'validation.json').read_text())
    names={x['db_id'] for x in old}
    groups['ambiqt']=key(names,[x['question'] for x in old],[checksum(ambiqt/(d+'.sqlite')) for d in names])
    for name in ['same185','extra87','mini']:
        folder=(e11 if name=='mini' else e11/name)/'inputs'
        data=list(map(json.loads,(folder/'public.jsonl').open()))
        names={x['db'] for x in data}
        groups[name]=key(names,[x['question'].split('\nContext:',1)[0] for x in data],
                         [checksum(folder/'databases'/d/(d+'.sqlite')) for d in names])
    result={}
    for panel in ['spider','bird']:
        taken,reserve=draw(work,panel)
        meta=json.loads((HERE/panel/'manifest.json').read_text())
        assert [i for i,x in taken]==meta['source_ids']
        imgs=meta['databases']
        assert not set(reserve)&set(imgs)
        curr=key(imgs,[x['question'] for i,x in taken],[r['db_sha'] for r in imgs.values()])
        rows={}
        for name,g in groups.items():
            overlap=[j for j,(i,x) in enumerate(taken) if norm(x['question']) in g['questions']]
            rows[name]=dict(shared_names=sorted(g['names']&curr['names']),
                            shared_files=sorted(g['images']&curr['images']),
                            shared_normalized_questions=len(g['questions']&curr['questions']),ids=overlap)
        result[panel]=dict(n=len(taken),unique_q=len(curr['questions']),against=rows)
        groups[panel]=curr
    packet(HERE/'overlap.json',result)
    print(json.dumps(result,indent=2))
if __name__=='__main__':audit(*map(Path,sys.argv[1:]))
