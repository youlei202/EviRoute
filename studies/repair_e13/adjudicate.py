"""Score a fixed E12 reference snapshot only after both families' decisions are locked."""
from runtime import (b, HERE, Path, closing, read, packet, freeze, json, checksum, observe,
                     ProcessPoolExecutor, dbpath, snapshot, digest, sys)
from containment import contains
from fixtures import canonical

OLD=HERE.parent/'repair_e12'

def lock_predictions():
    paths=['design.sha256','qwen.sha256','adjudicate.py','analyze.py','cross.py','prompt_checks.json']
    for panel in ('spider','bird'):
        paths.extend(f'{panel}/{k}' for k in ('manifest.json','qwen_masked.jsonl.gz','qwen_masks.json',
                     'prefix_Gemma31B.jsonl.gz','decisions_Gemma31B.jsonl.gz'))
        files=sorted((HERE/panel/'generation').glob('*.json*'))
        assert len(files)==18
        paths.extend(str(p.relative_to(HERE)) for p in files)
    packet(HERE/'blind.json',{k:checksum(HERE/k) for k in paths})

def block(job):
    work,panel,db,items=job
    out=[]
    with closing(snapshot(dbpath(work,panel,db))) as cx:
        for i,ref,original,labels in items:
            assert ref['db']==db==original['db'] and ref['id']==original['id']==i
            assert digest(ref['query'])==original['query_sha']
            gold=None
            if original['label'] is not None:
                info,tab=observe(cx,None,ref['query'])
                if info['label']!=original['label']:
                    out.append((i,None))
                    continue
                assert info['cols']==original['cols']
                gold=tab[0]
            cells=b.restore(work/panel/'cells_Gemma31B'/f'{i}.gz')
            assert set(cells)==set(labels)
            for q,v in cells.items():
                assert labels[q]==(canonical(v) if v is not None else None)
            out.append((i,dict(original,contains_Gemma31B=[contains(cells[q],gold) for q in labels])))
    return out

def adjudicate(work,panel,workers):
    folder=HERE/panel
    lock=json.loads((folder/'manifest.json').read_text())
    truth=work/panel/'gold.jsonl'
    assert checksum(truth)==lock['gold']
    refs=read(OLD/panel/'references.jsonl.gz')
    data=read(folder/'decisions_Gemma31B.jsonl.gz')
    jobs={}
    for i,(ref,r,target) in enumerate(zip(read(truth),data,refs,strict=True)):
        db=ref['db']
        assert (r['id'],r['db'])==(i,db)
        labels={q:r['observed'][q]['label'] for q in r['raw']}
        jobs.setdefault(db,[]).append((i,ref,target,labels))
    todo=[(work,panel,d,rows[k:k+4]) for k in range(0,max(map(len,jobs.values())),4)
          for d,rows in jobs.items() if k<len(rows)]
    with ProcessPoolExecutor(workers) as pool:
        out=dict(pair for part in pool.map(block,todo) for pair in part)
    retry=[]
    for db,items in jobs.items():
        for item in items:
            i=item[0]
            if out[i] is None:
                retry.append(i)
                out[i]=block((work,panel,db,[item]))[0][1]
            assert out[i] is not None,(panel,db,i)
    assert sorted(out)==list(range(lock['n']))
    freeze(folder/'references.jsonl.gz',[out[i] for i in range(len(out))])
    print(panel,len(out),'reference states verified, retries',retry,flush=True)

if __name__=='__main__':
    lock_predictions()
    for panel in ('spider','bird'):adjudicate(Path(sys.argv[1]),panel,int(sys.argv[2]))
