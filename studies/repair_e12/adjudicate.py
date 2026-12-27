"""One-way join to evaluator-only data, after every policy's decisions are frozen."""
from runtime import (b, HERE, Path, closing, read, packet, freeze, json, checksum, observe,
                     ProcessPoolExecutor, dbpath, snapshot, digest, sys)
from containment import contains
from fixtures import canonical
from sqlglot import parse_one
from sqlglot.errors import SqlglotError

def block(arg):
    work,panel,db,group=arg
    scored=[]
    with closing(snapshot(dbpath(work,panel,db))) as cx:
        for i,ref,original in group:
            assert ref['db']==db and ref['id']==i
            sql=ref['query']
            info,values=observe(cx,None,sql)
            gold=values[0] if values is not None else None
            try:ordered=parse_one(sql,read='sqlite').args.get('order') is not None
            except (SqlglotError,ValueError,TypeError,RecursionError,AttributeError):ordered=None
            summary=dict(id=i,db=db,query_sha=digest(sql),ordered=ordered,**info,
                         zero=bool(gold and len(gold)==1 and len(gold[0])==1 and gold[0][0]==0))
            for m,labels in original.items():
                cells=b.restore(work/panel/('cells_'+m)/f'{i}.gz')
                assert set(cells)==set(labels)
                for q,v in cells.items():
                    assert labels[q]==(canonical(v) if v is not None else None)
                summary['contains_'+m]=[contains(cells[q],gold) for q in labels]
            scored.append(summary)
    return scored

def locks():
    paths=['design.sha256','sources.json','panels.py','runtime.py','infer.py','worker.sh','adjudicate.py']
    for panel in ('spider','bird'):
        paths.append(f'{panel}/manifest.json')
        for m in ('8B','32B'):
            paths.extend(f'{panel}/{k}_{m}.jsonl.gz' for k in ('prefix','decisions'))
        paths.extend(str(p.relative_to(HERE)) for p in (HERE/panel/'generation').glob('*.json*'))
    packet(HERE/'blind.json',{k:checksum(HERE/k) for k in paths})

def adjudicate(work,panel,workers):
    folder=HERE/panel
    lock=json.loads((folder/'manifest.json').read_text())
    truth=work/panel/'gold.jsonl'
    assert checksum(truth)==lock['gold']
    refs=list(read(truth))
    allrecords={m:list(read(folder/f'decisions_{m}.jsonl.gz')) for m in ('8B','32B')}
    jobs={}
    for i,ref in enumerate(refs):
        db=ref['db'];origin={}
        for m,items in allrecords.items():
            r=items[i]
            assert (r['id'],r['db'])==(i,db)
            origin[m]={q:r['observed'][q]['label'] for q in r['raw']}
        jobs.setdefault(db,[]).append((i,ref,origin))
    jobs=[(work,panel,d,rows[k:k+4]) for k in range(0,max(map(len,jobs.values())),4)
          for d,rows in jobs.items() if k<len(rows)]
    with ProcessPoolExecutor(workers) as pool:
        out=[r for part in pool.map(block,jobs) for r in part]
    out.sort(key=lambda r:r['id'])
    assert len(out)==lock['n']
    freeze(folder/'references.jsonl.gz',out)
    print(panel,len(out),'references committed',flush=True)

if __name__=='__main__':
    locks()
    for panel in ('spider','bird'):adjudicate(Path(sys.argv[1]),panel,int(sys.argv[2]))
