"""Descriptive checks added after seeing four small positive point estimates.
Re-sample databases within panels, keeping both model outcomes on a question together.
"""
from collections import defaultdict
from pathlib import Path
import random,sys
from receipts import ROOT,PANELS,MODELS,tab
from score import save,rate,orig

def run(folder):
    records=[r for r in tab(folder/'records.csv') if r['task']=='main']
    overlap=[]; paired=[];keyed=defaultdict(dict)
    for x in records:
        key=(x['panel'],x['db'],int(x['source']))
        assert x['model'] not in keyed[key]
        keyed[key][x['model']]=x
    assert len(keyed)==4195 and all(len(v)==2 for v in keyed.values())
    for panel in PANELS:
        for m in MODELS:
            xs=[x for x in records if x['panel']==panel and x['model']==m]
            def changes(a,b):
                return {x['id'] for x in xs if x[a]=='1' and x[b]=='0'}
            cq,cc=changes('Q','M'),changes('C','M')
            lq,lc=changes('M','Q'),changes('M','C')
            overlap.append(dict(panel=panel,model=m,n=len(xs),Q_gain=len(cq),Q_loss=len(lq),
                Q_net=len(cq)-len(lq),C_gain=len(cc),C_loss=len(lc),C_net=len(cc)-len(lc),
                common_gain=len(cq&cc),common_loss=len(lq&lc),only_Q_gain=len(cq-cc),
                only_C_gain=len(cc-cq),also_Q_pct=rate(len(cc&cq),len(cc))))
    for a,b in [('safe_C','safe_Q'),('safe_B','safe_Q'),('safe_C','safe_B'),('C','Q'),('Q','M')]:
        rnd=random.Random(20261227)
        points=[];boots=[]
        def note(p,n,d,value,dist):
            paired.append(dict(panel=p,arm=a,base=b,n=n,dbs=d,pp=round(value,6),
                               lo=orig.pct(dist,.025),hi=orig.pct(dist,.975)))
        for panel in PANELS:
            stats=defaultdict(lambda:[0,0])
            for (p,db,_),two in keyed.items():
                if p!=panel:continue
                stats[db][0]+=1
                stats[db][1]+=sum(int(x[a])-int(x[b]) for x in two.values())/len(two)
            groups=[stats[k] for k in sorted(stats)]
            def mean(gs):return 100*sum(x[1] for x in gs)/sum(x[0] for x in gs)
            points.append(mean(groups))
            boots.append([mean(rnd.choices(groups,k=len(groups))) for _ in range(4000)])
            note(panel,sum(x[0] for x in groups),len(groups),points[-1],boots[-1])
        note('equal_panel',len(keyed),len({(p,d) for p,d,i in keyed}),sum(points)/2,
             [(x+y)/2 for x,y in zip(*boots,strict=True)])
    save(folder/'overlap.csv',overlap)
    save(folder/'paired_average.csv',paired)

if __name__=='__main__':run(ROOT/'analysis')
