"""Exploratory read-only probe, for use from the EviRoute repository. Needs DuckDB 1.4.3."""
from types import ModuleType
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import combinations
from pathlib import Path
import json, subprocess
import duckdb
REVISION="0dea55d9c66fa793ee7329b306477387fde7c28b"

def archived(name):
    path=f"{REVISION}:studies/{name}.py"
    s=subprocess.check_output(["git","show",path])
    module=ModuleType(name)
    exec(compile(s,path,'exec'),vars(module))
    return module

def ledger():
    grounds=[]
    for split in ('discovery','holdout'):
        raw=[json.loads(line) for line in Path('data',split+'.jsonl').read_text().splitlines()]
        ids={(r['root_shard'],r['payment_id']) for r in raw}
        grounds.append(ids)
        stats=defaultdict(Counter)
        freqs, choices=Counter(),Counter()
        for r in raw:
            m,g=r['monitor'],r['root_shard']
            key='pos' if max(m.values())>0 else 'zero' if max(m.values())==0 else 'neg'
            ranking=sorted(m,key=lambda t:(-m[t],t))
            posthoc=sorted(m,key=lambda t:(m[t]==0,-m[t],t))
            freqs[g]+=1
            choices[ranking[0]]+=1
            s=stats[key]
            s['n']+=1
            s['verified']+=bool(r['proofs'][ranking[0]])
            s['posthoc']+=bool(r['proofs'][posthoc[0]])
            s['fixed_ca']+=bool(r['proofs']['CA'])
            s['true_zero']+=(m[g]==0)
            s['oracle_signal']+=(sum(r["overpaid_by_shard"].values())==r['overpaid_by_shard'][g]==1)
        print(split,len(ids),'shuffle expected',sum(freqs[k]*choices[k] for k in freqs)/len(raw))
        print({k:dict(v) for k,v in stats.items()})
    print('common location-id pairs',len(grounds[0]&grounds[1]))

def fixture_tests():
    parcels=archived("balance_other")
    for case in parcels.CASES:
        with duckdb.connect(config={'threads':1,'enable_external_access':False}) as db:
            parcels.setup(db,case)
            for view,sql in parcels.initial()["files"].items():
                db.execute(f'CREATE VIEW {view} AS {sql}')
            counts=parcels._counts(case)
            actual={s:Counter(k for (k,) in db.execute(f'SELECT receipt_no FROM {s}').fetchall()) for s in counts}
            assert actual==counts
            print(case,'total path',[sum(c.values()) for c in counts.values()], 'per-step',parcels.truth(case), 'final',parcels.final_truth(case))
            restored=sum(actual['intake_lines'][k]>1 and actual['scanned_returns'][k]==1 for k in actual['signed_book'])
            print(case,'duplicated intake corrected at scans',restored)
    firefox=archived("step4_mozilla")
    records=[]
    for name,hidden in [('late','late'),('filtered','filtered'),('unknown','late'),('unknown','filtered')]:
        with duckdb.connect(config={'threads':1,'enable_external_access':False}) as db:
            firefox.setup(db,name,hidden=hidden)
            records.append({t:db.execute(f'SELECT * FROM {t} ORDER BY ALL').fetchall() for t in firefox.TABLES})
    print('retained, what differs', [k for k in records[0] if records[0][k]!=records[1][k]])
    print('expired, what differs', [k for k in records[2] if records[2][k]!=records[3][k]])
    assert records[2]==records[3]
    assert records[0]['yearly_actual']==records[1]['yearly_actual']

def test_finite_menu(cheap=False):
    # Analytic synthetic illustration, independent of all repository data.
    # Six hidden records, one per world. Only a paid hit returns its ID.
    worlds=tuple(range(6))
    actions={"coarse":(1,lambda w:('group',w//2))}
    for g in range(3):
        actions['test'+str(g)]=(1,lambda w,g=g: ('bit',w%2) if w//2==g else 'elsewhere')
    for i in worlds:
        actions['check'+str(i)]=(2,lambda w,i=i: ('proof',w) if i==w else 'no')
    if cheap: actions['combined']=(4,lambda w:('proof',w))
    @lru_cache(None)
    def opt(possible,available,budget,rounds):
        if not rounds or not budget: return 0
        best=0
        for n in range(1,min(budget,len(available))+1):
            for batch in combinations(available,n):
                cost=sum(actions[a][0] for a in batch)
                if cost>budget: continue
                groups=defaultdict(list)
                wins=0
                for w in possible:
                    observations=tuple(actions[a][1](w) for a in batch)
                    if ('proof',w) in observations: wins+=1
                    else: groups[observations].append(w)
                remain=tuple(a for a in available if a not in batch)
                best=max(best,wins+sum(opt(tuple(group),remain,budget-cost,rounds-1) for group in groups.values()))
        return best
    answers=[opt(worlds,tuple(actions),4,r) for r in range(1,5)]
    print('illustration with cheap compiled action' if cheap else 'illustration, separate actions',answers,'out of 6')
    assert answers==([6]*4 if cheap else [2,5,6,6])
if __name__=='__main__':
    ledger()
    fixture_tests()
    test_finite_menu()
    test_finite_menu(cheap=True)
