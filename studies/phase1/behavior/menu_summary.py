"""Secondary price/menu checks over the same 100 tables. No data downloads."""
from backend import P,MODELS,hashlib,lines,json
from analyze import paired
from collections import Counter
cases=[r for r in lines(P.parent/'research'/'crosscheck-ledger.jsonl') if r['dataset'] in ('pbi_500','bing21_500')]
tariff=json.loads((P/'tariff.json').read_text())
ref={}
selected={}
for r in sorted(cases,key=lambda r:hashlib.sha256(r['case_id'].encode()).hexdigest()):
    t=tariff[r['target_slot']-1]
    direct=r['methods']['early_join']
    assert (t['unlimited'],t['capped'],t['complete'])==(direct['uncapped'],direct['cost'],bool(direct['F']))
    selected.setdefault(r['table'],r['case_id'])
    ref[r['case_id']]=r
ids=list(selected.values())[:100]
assert len(ids)==100 and len(cases)==265
combined={}
for alias in MODELS:
    combos={}
    for mode in ('external','offered','prices','coverage'):
        entries=list(lines(P/mode/(alias+'-trials.jsonl')))
        G={(r['case'],r['order']):r for r in entries if r['arm'] in ('natural',mode)}
        assert len(G)==200 and set(c for c,i in G)==set(ids)
        combos[mode]=G
    opts={k:{i:r['F'] for i,r in v.items()} for k,v in combos.items()}
    for rule in ['early_join','edges','first','rare']:
        opts[rule]={(i,v):ref[i]['methods'][rule]['F'] for i in ids for v in (0,1)}
    summ={}
    for mode,G in combos.items():
        first=lambda r:r['steps'][0].split()[0]
        record=dict(n=len(G),tables=len(ids),F=sum(opts[mode].values()),first=dict(Counter(first(r) for r in G.values())),
           first_and_success=dict(Counter(first(r) for r in G.values() if r['F'])),avg_cost=sum(r['paid'] for r in G.values())/len(G),
           order_changes_first=sum(G[i,0]['steps'][0]!=G[i,1]['steps'][0] for i in ids),
           order_changes_F=sum(G[i,0]['F']!=G[i,1]['F'] for i in ids))
        record["versus"]={o:paired(opts[mode],opts[o],ids) for o in ['external','offered','prices','early_join'] if o!=mode}
        record["offered_switch_to_direct"]=sum(first(r)=='DIRECT' and first(combos['offered'][k])!='DIRECT' for k,r in G.items())
        record["offered_switch_from_direct"]=sum(first(r)!='DIRECT' and first(combos['offered'][k])=='DIRECT' for k,r in G.items())
        summ[mode]=record
        print(alias,mode,record['F'],record['first'],record['order_changes_F'],record['versus']['early_join'])
    combined[alias]=summ
(P/'menu-summary.json').write_text(json.dumps(combined,indent=2,ensure_ascii=False)+'\n')
