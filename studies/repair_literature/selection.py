"""Fixed-pool, single-state selection. No question, reference, other state, or fallback in choose()."""
import argparse
from fractions import Fraction
from common import Path, Counter, defaultdict, inputs, lines, pairs, pct, dump, compare

RULES=('FEQ','SQLPrompt','ExpeSQL','Freq','Vote','Refine')

def choose(rule,sql,outputs,weights):
    ok=[i for i,y in enumerate(outputs) if y is not None]
    assert len(ok)==len(weights)
    if not ok:return [],len(set(sql))
    if rule=='FEQ':
        return [ok[0]],len(set(sql[:ok[0]+1]))
    cost=len(set(sql))
    if rule in ('SQLPrompt','ExpeSQL'):
        # SQLPrompt (8)-(9) and the voting step (3) of ExpeSQL, given a common ordered list.
        hist=Counter(outputs[i] for i in ok)
        score={i:(hist[outputs[i]],-len(sql[i]) if rule=='ExpeSQL' else 0) for i in ok}
    else:
        # SIRIUS-SQL App. E (19)-(21). Weights are functions only of this list's SQLite outputs.
        score={}
        for i,(support,num,den) in zip(ok,weights,strict=True):
            consensus=Fraction(num,den)
            score[i]={'Freq':support,'Vote':consensus,'Refine':support+consensus}[rule]
    high=max(score.values())
    return [i for i in ok if score[i]==high],cost

def score_one(row,evidence,rule,targets,mode='canonical'):
    outputs=[p[0] for p in pairs(row)]
    assert evidence['valid']==[i for i,y in enumerate(outputs) if y is not None]
    options,cost=choose(rule,row['queries'],outputs,evidence[mode])
    cost+=row['extra']
    assert 0<=cost<=4
    # In a tie, one answer is shared by both scored intents. Never choose afresh for each intent.
    values=[outputs[j] for j in options]
    wins=[targets.count(v) for v in values] or [0]
    return dict(correct=wins[0],wrong=2-wins[0] if values else 0,abstain=0 if values else 2,
                tie=int(len(set(values))>1),low=min(wins),high=max(wins),sql=cost,
                choice=options[0] if options else None,co_winners=options,
                hit=[int(bool(values) and values[0]==t) for t in targets])

def run(root,dst):
    frozen=inputs()
    rows=[]
    for ev in lines(root/'visible.jsonl.gz'):
        m,i,arm=ev['model'],ev['id'],ev['source']
        g=frozen[m,i,'swap']
        row=g[arm]
        targets=[p[0] for p in g['raw']['refs']]
        assert len(row['queries'])<=4 and len(targets)==2
        meta=dict(model=m,id=i,source=arm,db=g['raw']['db'],batch=g['batch'])
        for rule in RULES:
            result=score_one(row,ev,rule,targets)
            for alt in ('order','names'):
                result[alt]=score_one(row,ev,rule,targets,alt)['correct'] if rule in ('Vote','Refine') else result['correct']
            rows.append(dict(**meta,rule=rule,**result))
    dump(dst,'selection.jsonl.gz',rows)
    summary=[]
    changes=[]
    for m in ['8B','32B']:
        for batch in ['all','A','B']:
            for rule in RULES:
                data={}
                for arm in ['raw','new']:
                    selected=[x for x in rows if x['model']==m and x['rule']==rule and x['source']==arm and
                              (batch=='all' or x['batch']==batch)]
                    n=len(selected)
                    assert n=={'all':320,'A':171,'B':149}[batch]
                    data[arm]={x['id']:x for x in selected}
                    sums={k:sum(x[k] for x in selected) for k in ('correct','wrong','abstain','tie','sql')}
                    assert sums['correct']+sums['wrong']+sums['abstain']==2*n
                    summary.append(dict(model=m,batch=batch,rule=rule,arm=arm,n=2*n,questions=n,**sums,
                        accuracy=pct(sums['correct'],2*n),mean_calls=round(sums['sql']/n,6),
                        max_calls=max(x['sql'] for x in selected),
                        **{k:pct(sum(x[k] for x in selected),2*n) for k in ('low','high','order','names')}))
                diffs=defaultdict(list)
                gain=loss=0
                for i,x in data['raw'].items():
                    y=data['new'][i]
                    assert x['db']==y['db']
                    diffs[x['db']].append((y['correct']-x['correct'])/2)
                    for a,b in zip(x['hit'],y['hit'],strict=True):
                        gain+=b>a
                        loss+=a>b
                changes.append(dict(model=m,batch=batch,rule=rule,gain=gain,loss=loss,net=gain-loss,
                                    **compare(diffs)))
    dump(dst,'selection.csv',summary)
    dump(dst,'selection_effects.csv',changes)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--src',required=True,type=Path)
    p.add_argument('--out',required=True,type=Path)
    a=p.parse_args()
    run(a.src,a.out)
