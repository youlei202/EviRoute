"""Independently verify CleanBench selection and recorded receipts against the
publisher's source files. Use the same local public cache as research/crosscheck.py,
or fetch the pinned files in memory. No content beyond counts is printed.
Usage: python3 supervisor-cleanbench.py [optional path to an upstream cache].
"""
import sys,csv,io,zipfile,json,hashlib,pathlib,tempfile
from urllib.request import urlopen
from collections import defaultdict, Counter

REV="692560977da274ea7de39b6abb163630c79487f7"
ROOT=pathlib.Path(__file__).parent
P=pathlib.Path(sys.argv[1]) if len(sys.argv)>1 else pathlib.Path(tempfile.gettempdir())/("eviroute-cleanbench-"+REV[:12])
BASE=f"https://raw.githubusercontent.com/kckevinchen/cleanbenchfull/{REV}"
def content(name, sha):
    p=P/name
    directory="reproducibility/table3" if name=="reference.json" else "benchmark"
    body=p.read_bytes() if p.exists() else urlopen(f"{BASE}/{directory}/{name}",timeout=60).read()
    assert hashlib.sha256(body).hexdigest()==sha
    return body
release=json.loads(content("release_manifest.json","11d9465b692b5ca643ec5c3675921879ad8554004dd53311e11b3f30f2293743"))
def raw(name):
    return io.BytesIO(content(name,release["files"][name]))
ref=json.loads(content("reference.json","d805f4fd5314dc5ba18ce33d2fad21c7608786a31f678ea63cfd1cbb34156caa"))
tables=ref["tables"]
no_score={(tables[d]["source"],r,c) for d,r,c in ref["immune"]}
gold={(tables[t["dataset"]]["source"],t["row"],t["col"]):t["accepted"] for t in ref["targets"]}
group={(tables[x['table']]["source"],x['local_row'],x['col']) for g in ref['consistency_groups'] for x in g['members']}
z=zipfile.ZipFile(raw('sanitized_sources.zip'))
indices={x['source']:x['exported_to_source'] for x in json.loads(z.read('_ROW_MAP.json'))['sources']}
n=defaultdict(Counter)
seen=defaultdict(list)
eligible=defaultdict(set)
actual={(r["table"],r["start"],r["column"]):r for r in map(json.loads,open(ROOT/'research'/'crosscheck-ledger.jsonl',encoding='utf-8')) if r['dataset'] in ('pbi_500','bing21_500')}
def sha(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
counts=Counter()
data={};D={}
for path in z.namelist():
    if not path.endswith('.csv'): continue
    d,f=path.split('/')
    with z.open(path) as st:
        reader=csv.reader(io.TextIOWrapper(st,encoding='utf-8-sig',newline=""))
        header=next(reader)
        vals=list(reader)
    assert f not in data
    data[f]=(header,vals)
    D[f]=d
def colidx(f,col):
    h=data[f][0]
    if col in h: return h.index(col)
    matches=[i for i,c in enumerate(h) if c.strip()==col.strip()]
    if not matches:return -1
    assert len(matches)==1
    return matches[0]
ignore=defaultdict(set)
for l in raw('ignored.jsonl'):
    obj=json.loads(l)
    f=obj['source'];kind=obj['scope']
    if f not in D:continue
    if kind=='csv':ignore[f].add((None,None))
    elif kind=='rows':ignore[f].add((obj['row'],None))
    elif kind=='columns':ignore[f].add((None,colidx(f,obj['column'])))
for l in raw('neutral_cells.jsonl'):
    obj=json.loads(l); f=obj['source']
    if obj['kind']=='skip' and obj['column'] and f in D:
      ignore[f].add((obj['row'],colidx(f,obj['column'])))
labels=defaultdict(dict)
for l in raw('benchmark_cell.json'):
    x=json.loads(l);f=x['source'];col=colidx(f,x['column'])
    assert col>=0 and (x["row"],col) not in labels[f]
    labels[f][x["row"],col]=x
    j=indices[f].index(x['row']) if f in indices else x['row']
    assert data[f][1][j][col]==x["original_value"]
for f,(h,vals) in data.items():
    d=D[f]; idx=indices.get(f,range(len(vals)))
    R=n[d];R['tables']+=1
    assert len(idx)==len(vals)
    for col in range(len(h)):
        R['cells']+=len(vals);R['tail']+=len(vals)%10
        for start in range(0,len(vals)-9,10):
            inds=idx[start:start+10]
            R['blocks']+=1
            issues=[labels[f].get((i,col),{}) for i in inds]
            err=[i for i,z in enumerate(issues) if z.get('status')=='error']
            R['zero' if not err else 'multi' if len(err)>1 else 'single']+=1
            if len(err)!=1: continue
            j,=err
            x=issues[j]
            if any(z.get('status')=='ambiguous' for z in issues):R['ambig']+=1;continue
            if (None,None) in ignore[f] or (None,col) in ignore[f] or any((i,None) in ignore[f] or (i,col) in ignore[f] for i in inds):R['ignored']+=1;continue
            if any((f,start+i,col) in group for i in range(10)):R['group']+=1;continue
            rep=x.get('corrected_value')
            if isinstance(rep,list) and len(rep)==1: rep=rep[0]
            if any((f,start+i,col) in no_score for i in range(10)): R['ignored']+=1; continue
            if type(rep)!=str or rep==x['original_value'] or gold.get((f,start+j,col))!=[rep]:R['no repair']+=1;continue
            if h.count(h[col])>1:R['duplicate header']+=1;continue
            R['selected']+=1
            eligible[d].add(f)
            arr=[v[col] for v in vals[start:start+10]]
            assert x['original_value']==arr[j]
            ordered=sorted(range(10),key=lambda p:(arr[p].encode('utf-8'),p))
            rar=Counter(arr)
            least=min(range(10),key=lambda p:(rar[arr[p]],p))
            R['extrema']+=int(j in (ordered[0],ordered[-1]))
            R['least']+=int(least==j)
            R['first']+=int(j==0)
            R['first3']+=int(j<3)
            # SQLite 3.46.1 traces cost 23+6*j for this LIMIT 1 plan.
            assert actual[f,start,col]['methods']['early_join']['uncapped']==23+6*j
            R['early']+=int(j<8)
            R['pos'+str(j+1)]+=1
            seen[d].append(tuple(arr))
            counts[(f,start,col)]=j+1
            r=actual[f,start,col]
            assert r["target_slot"]==j+1 and r["original_row"]==inds[j]
            items=[(k+1,str(i),a,rep if k==j else a,i,i) for k,(i,a) in enumerate(zip(inds,arr))]
            assert r["evidence_sha"]==sha(items[j]) and r['block_sha']==sha(arr)
            assert int(0<=j<8)==int(r["methods"]["early_join"]["F"])
            expected=dict(first=[0,1,2],delay=[0],rare=[least],delegate=[least],
                          early_join=[j] if j<8 else [],edges=[ordered[0],ordered[-1]],
                          unindexed_edges=[],all_pairs=[],full_join=[])
            for name,slots in expected.items():
                act=r['methods'][name]
                assert act['F']==int(j in slots)
                assert [k+1 for k in slots]==act['slots']
                assert sha([items[k] for k in slots])==act['receipt_sha']
                assert sum(n for n,interrupted in act['calls'])==act['cost']<=r['budget']==66
assert counts.keys()==actual.keys()
for d in n:
    n[d]["unique_tables"]=len(eligible[d])
    n[d]["unique_vectors"]=len(set(seen[d]))
print(json.dumps(dict(checked=len(counts),strategies=9,by_source=n),indent=2,sort_keys=True))
