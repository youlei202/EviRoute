"""Public tariff via 10 independent toy tables, without test labels or case values."""
from backend import P,js
import sys
sys.path.insert(0,str(P.parent/'research'))
from cases import database,execute
from plans import SQL
def calibrate():
    profiles=[]
    for slot in range(1,11):
        rows=[(j,str(j),'v'+str(j),('v' if slot!=j else 'w')+str(j),j,None) for j in range(1,11)]
        db=database(rows)
        full,c=execute(db,SQL['early_join'])
        partial,capped=execute(db,SQL['early_join'],cap=66)
        assert [x[0] for x in full]==[slot]
        assert partial is None or partial==full
        db.close()
        profiles.append(dict(slot=slot,unlimited=c,capped=capped,complete=bool(partial)))
    return profiles
if __name__=='__main__':
    data=js(calibrate())+'\n'
    path=P/'tariff.json'
    if path.exists():assert path.read_text()==data
    else:path.write_text(data)
    print(data)
