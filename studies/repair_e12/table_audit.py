"""Look across renamed tables using data prefixes only, without retaining cells."""
from collections import defaultdict
from contextlib import closing
from itertools import combinations
from pathlib import Path
import sys
from panels import snapshot, packet, digest, HERE
from families import relations

def run(work,e11,ambiqt):
    groups=defaultdict(list)
    for folder,p in [('spider',work/'spider/db'),('bird',work/'bird/db'),('ambiqt',ambiqt),
                     ('kaggle',e11/'same185/inputs/databases'),('mini',e11/'inputs/databases')]:
        for src in sorted(p.glob('*.sqlite' if folder in ('spider','bird','ambiqt') else '*/*.sqlite')):
            with closing(snapshot(src)) as cx:
                cx.text_factory=bytes
                for _,(name,cols) in relations(src).items():
                    if len(cols)<2:continue
                    rows=cx.execute('SELECT * FROM "'+name.replace('"','""')+'" LIMIT 128').fetchall()
                    if len(set(rows))<3:continue
                    groups[digest(repr(sorted(map(repr,rows))))].append([folder,src.stem,name,len(rows)])
    pairs=[]
    for group in groups.values():
        for left,right in combinations(group,2):
            if not {'spider','bird'}&{left[0],right[0]} or left[:2]==right[:2]:continue
            pairs.append([left,right])
    packet(HERE/'table_audit.json',pairs)
    print('Shared nontrivial table prefixes',len(pairs))
    for pair in pairs:print(*pair)
if __name__=='__main__':run(*map(Path,sys.argv[1:]))
