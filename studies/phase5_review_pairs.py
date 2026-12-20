"""Summarize the frozen Table 5 pair categories without deciding open reviews."""
import csv
from itertools import product
from phase5_review import load, DEST, require

CATEGORIES = ['both_F_B_wins_Y', 'both_F_C_wins_Y', 'B_alone_F_and_Y', 'C_alone_F_and_Y']


def possibilities(r):
    return [(f,y) for f in range(int(r['lower']['F']),int(r['upper']['F'])+1)
            for y in range(int(r['lower']['Y']),int(r['upper']['Y'])+1) if y<=f]


def analyze(scores):
    pairs=[]
    for slot,b in scores.items():
        if b['arm']!='B':
            continue
        c=scores[slot[:-1]+'C']
        row={k:b[k] for k in ('panel','model','request','state','seed')}
        require(all(c[k]==v for k,v in row.items()),slot)
        row.update(B=slot,C=c['slot'])
        flags=[]
        for (bf,by),(cf,cy) in product(possibilities(b),possibilities(c)):
            cases=(bf and cf and by and not cy,bf and cf and cy and not by,
                   by and not cf,cy and not bf)
            require(sum(cases)==abs(cy-by),slot)
            flags.append([int(v) for v in cases])
        for name,vals in zip(CATEGORIES,zip(*flags)):
            row[name+'_low']=min(vals)
            row[name+'_high']=max(vals)
        for arm,r in [('B',b),('C',c)]:
            row[arm+'_definite_failures']=' '.join(m for m in ('decision_ok','valid_ok','citations_ok')
                                                 if not r['upper'][m])
        pairs.append(row)
    require(len(pairs)==138,'Wrong pair count')
    return pairs


def summarize(pairs):
    groups=sorted({(r['panel'],r['model']) for r in pairs})
    totals=[]
    for p,m in groups:
        sub=[r for r in pairs if (r['panel'],r['model'])==(p,m)]
        results=dict(panel=p,model=m,n=len(sub))
        for name in CATEGORIES:
            for side in ('low','high'):
                k=name+'_'+side
                results[k]=sum(r[k] for r in sub)
        totals.append(results)
    return totals


def save(path,rows):
    if path.exists():
        with path.open() as f:
            require(list(csv.DictReader(f))==[{k:str(v) for k,v in row.items()} for row in rows],
                    f'Different archived rows {path}')
        return
    with path.open('x') as out:
        writer=csv.DictWriter(out,fieldnames=list(rows[0]),lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


if __name__=='__main__':
    pairs=analyze(load()[0])
    DEST.mkdir(exist_ok=True)
    save(DEST/'pair_bounds.csv',pairs)
    save(DEST/'summary.csv',summarize(pairs))
