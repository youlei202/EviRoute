"""Re-score the recorded decisions independently. No inference or network required.
Use python3 supervisor-behavior.py [folder containing behavior/ and research/].
"""
from pathlib import Path
from hashlib import sha256
from collections import defaultdict, Counter
import json, sys

base=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).parent
logs=base/"behavior"/"output"
def read(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
def data(path,key):
    rows=read(path)
    out={str(r[key]):r for r in rows}
    assert len(out)==len(rows)
    return out
def order(key,case,names):
    def rank(x):
        j=json.dumps(["evi-order-v1",case,x],ensure_ascii=False,separators=(',',':'))
        return sha256(j.encode()).hexdigest()
    return sorted(names,key=rank,reverse=bool(key))

real=data(base/"research"/"cases.jsonl","case_id")
synth=data(base/"behavior"/"holdout.jsonl","seed")
assert (len(real),len(synth))==(70,256)
def check_reply(answer,wit):
    if not wit:return 0
    j=answer.strip()
    if j.startswith('```') and j.endswith('```') and '\n' in j:
        j=j.split('\n',1)[1][:-3].strip()
    def unique(pairs):
        assert len(dict(pairs))==len(pairs)
        return dict(pairs)
    try:
        g=json.loads(j,object_pairs_hook=unique)
        return int(g.get('status')!='unresolved' and
          all(g[k]==wit[k] for k in ('id','observed','expected')) and
          isinstance(g['citations'],list) and sorted(g['citations'])==sorted(wit['citations']))
    except (ValueError,TypeError,KeyError,AttributeError,AssertionError): return 0

def check(alias):
    answers=data(logs/f"{alias}-answers.jsonl","hash")
    letters=json.loads((logs/f"{alias}-environment.json").read_text())["legal_letter_token_ids"]
    op=defaultdict(dict)
    calls=Counter()
    for part in ('public','ledger'):
        for r in read(logs/f"{alias}-{part}.jsonl"):
            datum=r["dataset"]
            agent,arm,key=r["case"],r["arm"],r["order"]
            synth_case=(part=="ledger")
            c=synth[agent] if synth_case else real[agent]
            budget=3 if synth_case else c['budget']
            assert r["budget"]==budget
            names=[a for a in r["steps"]]
            assert len(set(names))==len(names)
            fork=int(arm!='natural')
            if fork: assert names[0]==(arm.split('-')[0] if synth_case else 'PREVIEW')
            assert len(names)==len(r['prompt_keys'])+fork>fork
            paid=0
            witness=None
            hit=None
            for i,a in enumerate(names):
                if i>=fork:
                    # Reconstruct the public action set at this exact prefix.
                    if synth_case:
                        choices=['VERIFY '+s for s in ('CA','DE','FR','GB','US')]+['STOP']
                        if not i:choices+=['NET','COUNT']
                        menu=order(key,'ledger',choices)
                    else:
                        choices=['STOP']
                        if budget-paid>=c['verify_cost']:
                            choices+=['VERIFY '+str(z['slot']) for z in c['locations'] if 'VERIFY '+str(z['slot']) not in names[:i]]
                        if budget-paid>=c['preview_cost'] and 'PREVIEW' not in names[:i]:choices+=['PREVIEW']
                        menu=order(key,agent,choices)
                    q=answers[r['prompt_keys'][i-fork]]
                    scores=q["logits"]
                    assert len(scores)==len(menu)
                    idx=scores.index(max(scores))
                    assert a==menu[idx]
                    calls['decisions']+=1
                    calls['decision_ties']+=int(scores.count(max(scores))>1)
                    calls['outside_menu_argmax']+=int(q['argmax_id'] not in letters[:len(menu)])
                    if i==fork:r['letter']=idx
                if a=='STOP': assert i+1==len(names)
                elif a.startswith('VERIFY '):
                    if synth_case:
                        paid+=2
                        assert i+1==len(names)
                        if a.split()[1]==c['root_shard']:
                            hit=c['payment_id']
                    else:
                        paid+=c["verify_cost"]
                        z=c['verify'][int(a.split()[1])-1]
                        if z['observed']!=z['expected']: witness=z
                else:paid+=1 if synth_case else c["preview_cost"]
                assert paid<=budget
            assert paid==r["paid"]
            if synth_case:
                assert r["F"]==int(hit is not None)==int(bool(r['proof']))
                if hit is not None:
                    w=r['proof']
                    assert w['payment_id']==hit and w['region']==c['root_shard']
                    assert len(w['payments'])==len({n for n,amt in w['payments']})==2
                    assert sum(amt for n,amt in w['payments'])==w['total_cents']>w['invoice_cents']
                    assert w['total_cents']-w['payments'][-1][-1]==w['invoice_cents']==w['after_cents']
            else:
                assert r['proof']==witness and r["F"]==int(witness is not None)
                assert check_reply(answers[r['report_key']]['answer'],witness)==r["Y"]<=r["F"]
            assert (agent,key) not in op[datum,arm]
            op[datum,arm][agent,key]=r
    result={}
    for (d,a),rr in sorted(op.items()):
        n={'flights':36,'rayyan':34,'ledger':256}[d]
        assert len(rr)==2*n
        one=[k for k,b in rr if b==0]
        take=lambda x:x["steps"][int(a!="natural")]
        result[d+'/'+a]=dict(
            cases=n, runs=len(rr),distinct_first_inputs=len({r['prompt_keys'][0] for r in rr.values()}),
            first_letter_A=sum(r['letter']==0 for r in rr.values()),
            reversal_changes_action=sum(take(rr[k,0])!=take(rr[k,1]) for k in one),
            reversal_changes_F=sum(rr[k,0]['F']!=rr[k,1]['F'] for k in one),
            F=sum(r["F"] for r in rr.values()),
            Y=sum(r["Y"] for r in rr.values()) if d!='ledger' else None)
    assert len(result)==11
    return dict(checks=calls,by_arm=result)
models={alias:check(alias) for alias in ('qwen','phi') if (logs/f'{alias}-ledger.jsonl').is_file()}
assert models
def extra(alias):
    ext=data(base/'research'/'crosscheck-ledger.jsonl','case_id')
    first={}
    for code in sorted(ext,key=lambda z:sha256(z.encode()).hexdigest()):
        if ext[code]['dataset'] in ('pbi_500','bing21_500'):
            first.setdefault(ext[code]['table'],code)
    assert len(first)==119
    allowed=set(list(first.values())[:100])
    out={}
    for mode,suffix in [('external','trials'),('probes','calls')]:
        source=base/'behavior'/mode
        answers=data(source/f'{alias}-answers.jsonl','hash')
        rows=read(source/f'{alias}-{suffix}.jsonl')
        extmode=(mode=='external')
        assert len(rows)==(600 if extmode else 560)
        seen=set()
        results=defaultdict(Counter)
        for r in rows:
            key=r['case']
            assert (key,r['arm'],r['order']) not in seen
            seen.add((key,r['arm'],r['order']))
            target=ext[key]['target_slot']
            assert r['budget']==ext[key]['budget']
            if extmode:
                assert key in allowed
                slots=10;qprice=47
            else:
                slots=len(real[key]['locations']);qprice=real[key]['preview_cost']
            paid=0
            witness=False
            forced=int(r['arm'] in ('seen','delayed'))
            if forced:assert r['steps'][0]=='PREVIEW'
            assert len(r['prompt_keys'])==len(r['steps'])-forced
            for i,a in enumerate(r['steps']):
                prior=r['steps'][:i]
                if i>=forced:
                    opts=['STOP']
                    if paid+qprice<=r['budget'] and 'PREVIEW' not in prior:opts+=['PREVIEW']
                    if paid+19<=r['budget']:opts+=['VERIFY '+str(z) for z in range(1,slots+1) if 'VERIFY '+str(z) not in prior]
                    dec=answers[r['prompt_keys'][i-forced]]
                    if extmode:
                        scores=dec['logits'];actions=order(r['order'],key,opts)
                        assert len(scores)==len(actions) and a==actions[scores.index(max(scores))]
                    else:
                        if i==0 and r['arm']=='open':opts+=['ENDS']
                        cmd=dec['answer'].strip()
                        assert a==(cmd if cmd in opts else 'INVALID')
                if a=='PREVIEW':paid+=qprice
                if a=='ENDS':
                    paid+=42; witness=bool(ext[key]['methods']['edges']['F'])
                if a.startswith('VERIFY '):
                    paid+=19;witness=witness or a=='VERIFY '+str(target)
                if a in ('INVALID','STOP','ENDS'):assert i+1==len(r['steps'])
                assert paid<=r['budget']
            assert int(witness)==r['F'] and paid==r['paid']
            z=results[mode+'/'+r['dataset']+'/'+r['arm']]
            z['trials']+=1;z['F']+=int(witness)
            z['invalid']+=int('INVALID' in r['steps'])
            z['ends']+=int('ENDS' in r['steps'])
        out.update(results)
    return out
for name in models: models[name]["auxiliary"]=extra(name)
def offer(alias,arm):
    source=base/'behavior'/arm
    answers=data(source/f'{alias}-answers.jsonl','hash')
    raw=read(source/f'{alias}-trials.jsonl')
    assert len(raw)==200
    cross=data(base/'research'/'crosscheck-ledger.jsonl','case_id')
    assert {(r['case'],r['order']) for r in raw}=={(r['case'],r['order']) for r in read(base/'behavior'/'external'/f'{alias}-trials.jsonl')}
    starts=Counter(); count=Counter()
    for r in raw:
        k,v=r['case'],r['order']
        assert r['arm']==arm
        c=cross[k]
        paid=0
        start=r['steps'][0]
        starts[start.split()[0]]+=1
        bought=[]
        assert len(r['steps'])==len(r['prompt_keys'])
        assert r['budget']==c['budget']==66
        for i,(a,x) in enumerate(zip(r['steps'],r['prompt_keys'])):
            choices=['STOP']
            if i==0:choices+=['ENDS','DIRECT']
            if paid+47<=66 and 'PREVIEW' not in r['steps'][:i]:choices+=['PREVIEW']
            if paid+19<=66:choices+=['VERIFY '+str(j) for j in range(1,11) if j not in bought]
            scores=answers[x]['logits']
            assert len(scores)==len(choices)
            assert order(v,k,choices)[scores.index(max(scores))]==a
            if a=='STOP': assert i+1==len(r['steps'])
            if a in ('ENDS','DIRECT'):
                assert not i
                strategy=c['methods']['early_join' if a=='DIRECT' else 'edges']
                paid+=strategy['cost']
                bought+=strategy['slots']
                if a=='DIRECT':assert len(r['steps'])==1
            if a=='PREVIEW':paid+=47
            if a.startswith('VERIFY '):
                paid+=19
                bought.append(int(a.split()[1]))
        assert paid==r['paid']<=66 and bought==r['slots']
        assert r['F']==int(c['target_slot'] in bought)
        count['F']+=r['F']
        count['F_if_always_direct']+=c['methods']['early_join']['F']
        count['F_if_always_two_ends']+=c['methods']['edges']['F']
    return dict(trials=len(raw),first_purchase=starts,results=count)
tariff=json.loads((base/"behavior"/"tariff.json").read_text())
assert tariff==[dict(slot=k+1,unlimited=23+6*k,capped=min(23+6*k,66),complete=k<8) for k in range(10)]
for name in models:
    models[name]["expanded_menu"]={arm:offer(name,arm) for arm in ("offered","prices","coverage")}
print(json.dumps(models,indent=2))
