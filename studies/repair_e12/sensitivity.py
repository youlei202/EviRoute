"""Re-estimate fixed contrasts after dropping databases shared with older work."""
from analyze import *
def run(folder):
    pairs=json.loads((HERE/'table_audit.json').read_text())
    skip=defaultdict(set)
    for row in pairs:
        if sum(x[0] in ('bird','spider') for x in row)==1:
            for p,d,t,n in row:
                if p in ('bird','spider'):skip[p].add(d)
    assert skip=={'bird':{'world','music_tracker'},'spider':{'address_1'}}
    remap={'retail_complains':'regional_sales','simpson_episodes':'law_episode'}
    summary=[];effects=[]
    for p in ('spider','bird'):
        for m in ('32B','8B'):
            raw=load(p,m)
            good=[x for x in raw if x['db'] not in skip[p]]
            assert len(good)==(2067 if p=='spider' else 2002)
            for cond,part in [('no_shared',good),('cluster_families',[
                    dict(x,db=remap.get(x['db'],x['db'])) for x in good])]:
                if p=='spider' and cond=='cluster_families':continue
                meta=dict(panel=p,model=m,check=cond)
                for online in ([False,True] if m=='32B' else [False]):
                    g=[x for x in part if not online or x['agree']]
                    summary.append(dict(**meta,**diagnostics(g,online)))
                    for a,b in (PDESIGN if online else DESIGN):
                        effects.append(dict(**meta,**compare(g,a,b)))
    save(folder/'retained.csv',summary)
    save(folder/'retained_contrasts.csv',effects)
if __name__=='__main__':run(Path(sys.argv[1]) if len(sys.argv)>1 else HERE/'analysis')
