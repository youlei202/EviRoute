"""Sensitivity to wall-clock drift, reference censoring and repeated questions."""
from analyze import *
def run(folder):
    diffs={x['observed']['id'] for x in json.loads((HERE/'replay/recheck.json').read_text())}
    extra=[];effect=[]
    for panel in ('bird','spider'):
        for m in ('32B','8B'):
            pool=load(panel,m)
            for tag in ('all','verified','remove_drift'):
                rows=[r for r in pool if (tag!='remove_drift' or panel!='bird' or r['id'] not in diffs)
                      and (tag!='verified' or r['verified'])]
                if tag=='remove_drift' and panel!='bird':continue
                for on in ([False,True] if m=='32B' else [False]):
                    g=[r for r in rows if not on or r['agree']]
                    key=dict(panel=panel,model=m,variant=tag)
                    extra.append(dict(**key,**diagnostics(g,on)))
                    for a,b in (PDESIGN if on else DESIGN):
                        info=compare(g,a,b)
                        sa,sb=summarize(g,a),summarize(g,b)
                        effect.append(dict(**key,**info,**{k:round(sa[k]-sb[k],5) for k in
                           ('ranked_order','empty_width','equal_sql','equal_db')}))
    save(folder/'stability.csv',extra)
    save(folder/'stability_contrasts.csv',effect)
    ceilings=[]
    for r in extra:
        # Selective uses Joint exactly on alerts. Its wins and losses identify
        # which of the two kinds of disagreement fall inside the alert set.
        n=r['n']
        assert r['recovered']<=r['only_joint'] and r['broken']<=r['only_sample']
        ceilings.append(dict(panel=r['panel'],model=r['model'],task=r['task'],variant=r['variant'],
            n=n,alerts=r['trigger'],joint_only_seen=r['recovered'],sample_only_seen=r['broken'],
            joint_only_hidden=r['only_joint']-r['recovered'],sample_only_hidden=r['only_sample']-r['broken'],
            joint_only=r['only_joint'],sample_only=r['only_sample'],
            net_pp=rate(r['recovered']-r['broken'],n),
            retain_alerts_max_pp=rate(r['recovered'],n),free_choice_max_pp=rate(r['only_joint'],n),
            over_better_fixed_max_pp=rate(min(r['only_joint'],r['only_sample']),n),
            two_pp_questions=math.ceil(.02*n)))
    save(folder/'opportunity.csv',ceilings)
if __name__=='__main__':run(Path(sys.argv[1]) if len(sys.argv)>1 else HERE/'analysis')
