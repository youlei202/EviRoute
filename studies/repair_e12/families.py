"""Look for near-copy databases by matching table and column names and data prefixes."""
from collections import defaultdict
from contextlib import closing
from itertools import combinations
from pathlib import Path
import json, sys, re
from panels import snapshot, packet, digest, HERE
from overlap import norm

def relations(p):
    items={}
    with closing(snapshot(p)) as cx:
        for t, in cx.execute("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
            columns=[r[0] for r in cx.execute("SELECT name FROM pragma_table_info(?)",(t,))]
            items[norm(t)]=(t,tuple(norm(c) for c in columns))
    return items

def prefix(p,table):
    with closing(snapshot(p)) as cx:
        cx.text_factory=bytes
        rows=cx.execute('SELECT * FROM "'+table.replace('"','""')+'" LIMIT 128').fetchall()
        return digest(repr(rows)) if rows else None

def run(work,e11,ambiqt):
    groups={}
    for folder,p in [('spider',work/'spider/db'),('bird',work/'bird/db'),('ambiqt',ambiqt),
                     ('kaggle',e11/'same185/inputs/databases'),('mini',e11/'inputs/databases')]:
        for src in p.glob('*.sqlite' if folder in ('spider','bird','ambiqt') else '*/*.sqlite'):
            groups[folder,src.stem]=(src,relations(src))
    out=[]
    for ((pa,a),(f,aa)),((pb,b),(g,bb)) in combinations(sorted(groups.items()),2):
        if not {'spider','bird'}&{pa,pb}:continue
        left={(t,c) for t,(name,cols) in aa.items() for c in cols}
        right={(t,c) for t,(name,cols) in bb.items() for c in cols}
        j=len(left&right)/max(1,len(left|right))
        same=sorted(t for t in aa.keys()&bb.keys() if aa[t][1]==bb[t][1] and len(aa[t][1])>=2)
        copied=[]
        for t in same:
            h=prefix(f,aa[t][0])
            if h and h==prefix(g,bb[t][0]):copied.append(t)
        if (j>=.35 and len(left&right)>=3) or copied:
            out.append(dict(first=[pa,a],second=[pb,b],jaccard=round(j,5),common=len(left&right),
                            same_schema=same,matching_nonempty_prefix=copied))
    counts={p:sum(a==p for a,b in groups) for p in sorted({p for p,d in groups})}
    packet(HERE/'families.json',dict(counts=counts,pairs=out))
    print(counts,len(out))
    for k in out:print(k['first'],k['second'],k['jaccard'],len(k['matching_nonempty_prefix']))
if __name__=='__main__':run(*map(Path,sys.argv[1:]))
