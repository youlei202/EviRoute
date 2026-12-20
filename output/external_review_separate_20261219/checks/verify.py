"""Independently recompute field decisions from isolated votes and compare all group and pair counts."""
from pathlib import Path
import json,csv,itertools,re
from collections import Counter,defaultdict
D=Path(__file__).resolve().parents[1]
S=D.parents[1]/'results/studies/external_agents_v1_scores'
C=D/'comparison'
def records(p):
    with p.open(encoding='utf-8-sig') as f:return list(csv.DictReader(f))
def span(bounds):
    a,b=bounds
    return str(a) if a==b else f'{a}–{b}'
def sets(x):
    return set(re.findall('[0-9]+',x))
def unpack(text):
    z=text.split('–')
    return int(z[0]),int(z[-1])
def index(r):
    return r['panel'],r['model'],r['arm']
if not __debug__:raise SystemExit('assertions required')
src=records(S/'paired.csv')
assert len(src)==276
keys=json.loads((D/'review-key.json').read_text())
votes={}
for i in ('1','2'):
    qs=json.loads((D/'reviewers'/i/'packets.json').read_text())
    vs=records(D/'reviewers'/i/'votes.csv')
    assert len(qs)==len(vs)==len(set(x['id'] for x in vs))==266
    votes[i]={}
    for v in vs:
        a=v['id']
        q=qs[a]
        obs={str(o['id']) for o in q['observations'] if o['result']['ok']}
        assert sets(v['supporting_tool_ids'])<=obs and v['reason'].strip()
        if v['cited']=='1':assert q['citations'] and set(map(str,q['citations']))<=obs
        votes[i][keys[i][a]]=v
assert votes['1'].keys()==votes['2'].keys()=={x['slot'] for x in src if x['pending']}
out={x['slot']:x for x in records(C/'paired_detail.csv')}
assert len(out)==276
bounds=defaultdict(lambda:defaultdict(list))
pairclass=defaultdict(lambda:defaultdict(list))
seen,reviewed,pending,unresolved,ym,proof=Counter(),Counter(),Counter(),Counter(),Counter(),Counter()
for x in src:
    sid=x['slot']
    g=index(x)
    assert g==index(out[sid])
    reviewed_values={}
    for m,col in [('first','first'),('F','F'),('citations_ok','cited'),('decision_ok',None),('valid_ok',None)]:
        initial=tuple(int(x[side+'_'+m]) for side in ['lower','upper'])
        pair=initial
        if initial[0]!=initial[1]:
            u,w=[votes[i][sid][col] for i in '12']
            pending[m]+=1
            if u==w and u in ('0','1'):
                pair=(int(u),int(u))
                reviewed[m]+=1
            else: unresolved[m]+=1
        reviewed_values[m]=pair
    reviewed_values['Y']=tuple(int(a and b and c) for a,b,c in zip(*(reviewed_values[k] for k in ['decision_ok','valid_ok','citations_ok'])))
    for m,interval in reviewed_values.items():
        assert out[sid]['reviewed_'+m]==span(interval),(sid,m)
        bounds[g][m].append(interval)
    if x['lower_Y']!=x['upper_Y']:
        ym[span(reviewed_values['Y'])]+=1
    if x['pending']:
        a,b=[votes[i][sid] for i in '12']
        if a['F']==b['F']=='1':
            proof['both_full']+=1
            if sets(a['supporting_tool_ids'])!=sets(b['supporting_tool_ids']):proof['different_sets']+=1
    cf,cy=int(x['C_F']),int(x['C_Y'])
    ranges=[range(lo,hi+1) for lo,hi in [reviewed_values['F'],reviewed_values['Y']]]
    options=[]
    for f,y in itertools.product(*ranges):
        if y>f:continue
        options.append((int(cf and f and cy and not y),int(cf and f and y and not cy),int(cy and not f),int(y and not cf)))
    for col,nums in zip(('both_F_C_wins_Y','both_F_external_wins_Y','C_alone_F_and_Y','external_alone_F_and_Y'),zip(*options)):
        pairclass[g][col].append((min(nums),max(nums)))
    seen[g]+=1
assert len(seen)==8
for filename,ref in [('groups.csv',bounds),('pair_counts.csv',pairclass)]:
    rows=records(C/filename)
    assert len(rows)==8 and {index(r) for r in rows}==set(seen)
    for r in rows:
        g=index(r)
        assert int(r['n'])==seen[g]
        for k,items in ref[g].items():
            v=tuple(map(sum,zip(*items)))
            if filename=='groups.csv':assert unpack(r['reviewed_'+k])==v
            else:assert (int(r[k+'_low']),int(r[k+'_high']))==v
assert sum(pending.values())==694 and sum(ym.values())==128
print('Verified all 276 original slots and eight groups for both decision bounds and paired outcomes.')
print('Pending fields',dict(pending),'consensus',dict(reviewed),'remaining',dict(unresolved))
print('Formerly pending Y',dict(ym),'Supporting call sets',dict(proof))
