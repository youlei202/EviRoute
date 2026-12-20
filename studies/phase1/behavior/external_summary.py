"""Audit the local model traces using only the source coordinates and the anonymous audit ledger."""
from backend import P,MODELS,hashlib,lines,json
from analyze import stats,evidence,paired
from collections import Counter,defaultdict
def compact(rows,ids,refs):
    base=stats(rows,ids)
    tables=[refs[i] for i in ids]
    base['plans']={tag:sum(x['methods'][tag]['F'] for x in tables) for tag in tables[0]['methods']}
    base['source_groups']=len({r['source_group'] for r in tables})
    base['distinct_blocks']=len({r['block_sha'] for r in tables})
    base['cases']=len(ids)
    for name in ['natural','seen','delayed']:
        target={(r['case'],r['order']):r for r in rows if r['case'] in ids and r['arm']==name}
        vals=evidence(target,ids)
        for tag in ('early_join','first','rare','edges'):
            ref={(i,k):refs[i]['methods'][tag]['F'] for i,k in vals}
            base['contrasts'][name+'_minus_'+tag]=paired(vals,ref,ids)
        macro=defaultdict(list)
        for (i,k),f in vals.items():macro[refs[i]['source_group']].append(f)
        base['arms'][name]['source_macro_percent']=round(100*sum(sum(v)/len(v) for v in macro.values())/len(macro),2)
    return base
def main():
    allrows=[r for r in lines(P.parent/'research'/'crosscheck-ledger.jsonl') if r['dataset'] not in ('flights','rayyan')]
    assert len(allrows)==265
    selected={}
    for r in sorted(allrows,key=lambda r:hashlib.sha256(r['case_id'].encode()).hexdigest()):
        selected.setdefault(r['table'],r)
    assert len(selected)==119
    refs={r['case_id']:r for r in list(selected.values())[:100]}
    answer={}
    for alias in MODELS:
        logs=list(lines(P/'external'/(alias+'-trials.jsonl')))
        assert len(logs)==600 and set(r['case'] for r in logs)==set(refs)
        for r in logs:
            z=refs[r['case']]
            assert r['budget']==z['budget']==66 and r['paid']==sum(47 if s=='PREVIEW' else 19 if s.startswith('VERIFY ') else 0 for s in r['steps'])<=66
            assert r['F']==int('VERIFY '+str(z['target_slot']) in r['steps'])==int(bool(r['proof_hash']))
        answer[alias]={}
        for source in ['total','bing21_500','pbi_500']:
            ids=[i for i in refs if source=='total' or refs[i]['dataset']==source]
            b=compact(logs,ids,refs)
            answer[alias][source]=b
            print(alias,source,len(ids),b['source_groups'],{k:v['F'] for k,v in b['arms'].items()},b['plans'],b['contrasts']['seen_minus_delayed'])
    (P/'external-summary.json').write_text(json.dumps(answer,indent=2,ensure_ascii=False)+'\n')
if __name__=='__main__':main()
