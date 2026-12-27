"""Rebuild only the public E13 panels without writing to the archived E12/13 trees."""
from pathlib import Path
import sys
from receipts import ROOT,OLD,meta,sha
sys.path.insert(0,str(OLD))
import panels,sources

def verify(work,panel):
    base=OLD/panel/'manifest.json'
    target=meta(base)
    assert sha(work/panel/'public.jsonl')==target['public']
    files={p.stem for p in (work/panel/'db').glob('*.sqlite')}
    assert files==set(target['databases']) and not files&set(target['reserved'])
    for name,row in target['databases'].items():
        file=panels.dbpath(work,panel,name)
        assert file.stat().st_size==row['size'] and sha(file)==row['db_sha'],name
    print(panel,len(files),'snapshots verified,',target['n'],'questions',flush=True)

def restore(work):
    work.mkdir(parents=True,exist_ok=True)
    (work/'prepare').mkdir(exist_ok=True)
    panels.HERE=work/'prepare'
    sources.HERE=panels.HERE
    sources.fetch(work,work)
    assert (panels.HERE/'sources.json').read_bytes()==(OLD/'sources.json').read_bytes()
    for panel in ('spider','bird'):
        panels.prepare(work,panel)
        assert (panels.HERE/panel/'manifest.json').read_bytes()==(OLD/panel/'manifest.json').read_bytes()
        verify(work,panel)

if __name__=='__main__':
    work=Path(sys.argv[1]).resolve()
    if sys.argv[2:]==['--check']:
        for panel in ('spider','bird'):verify(work,panel)
    else:
        assert len(sys.argv)==2
        restore(work)
