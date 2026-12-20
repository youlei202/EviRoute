"""Offline double review of the supplemental procedures; never writes to the frozen sources."""
import csv, json, secrets, sys, itertools, shutil, copy, tempfile, re, statistics
from pathlib import Path
from collections import Counter, defaultdict
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"studies"))
from phase5_review import ROOT, HEADER, FIELDS, require, digest, read, validate, reconcile

BASE=ROOT/'output/external_review_separate_20261219'
SRC=ROOT/'results/studies/external_agents_v1_scores'
INP=ROOT/'local/external_agents_v1_v2/data/collection'
RULES=ROOT/'results/studies/phase5_agent/review.md'
METRICS=('first','F','citations_ok','decision_ok','valid_ok','Y')
def writecsv(p, rows, header=None):
    with p.open('x',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=header or list(rows[0]))
        w.writeheader()
        w.writerows(rows)

def load_inputs():
    for line in (SRC/'SHA256SUMS').read_text().splitlines():
        expected,name=line.split(None,1)
        require(digest(SRC/name)==expected,'automatic scores changed')
    au=read(SRC/'audit.json')
    for name,expected in au['inputs'].items():
        require(digest(ROOT/name)==expected,'changed '+name)
    with (SRC/'paired.csv').open(encoding='utf-8-sig') as f:
        rows=list(csv.DictReader(f))
    require(len(rows)==len({r['slot'] for r in rows})==276,'registration')
    scores={}
    packets={}
    prompt=read(ROOT/'results/studies/phase5_rq1/prompts.json')
    filelist,=(INP.parent/'logs').glob('checksums-*')
    hashes={name:h for h,name in (line.split(None,1) for line in filelist.read_text().splitlines())}
    for row in rows:
        slot=row['slot']
        recpath=INP/(slot+'.json')
        require(digest(recpath)==hashes['collection/'+recpath.name],'mismatched archive')
        rec=read(recpath)
        require(all(str(rec['task'][k])==row[k] for k in ('panel','state','request','model','seed','arm','slot')),'task')
        r={side:{k:bool(int(row[side+'_'+k])) for k in METRICS} for side in ('lower','upper')}
        r['pending']=row['pending'].split()
        require(set(r['pending'])=={k for k in METRICS if r['lower'][k]!=r['upper'][k]},'bounds')
        scores[slot]=r
        if not r['pending']: continue
        tr=rec['trace']
        steps=tr['steps']
        info=json.loads(prompt[row['request']]['messages'][1]['content'].splitlines()[-1])
        require(set(info)=={'business_key','upstream','report_sql','tables'},'report fields')
        obs=[dict(id=s['id'],sql=s['action']['sql'],result=s['reply']) for s in steps if 'id' in s]
        require([s['id'] for s in obs]==list(range(1,len(obs)+1)),'call IDs')
        pkt=dict(report=info,observations=obs,citations=(steps[-1]['action'] or {}).get('submit',{}).get('citations',[]))
        require(not any(x in json.dumps(pkt).lower() for x in ['spider','thucy','qwen','gpt-oss','x1-p51','/users/','/home/']),'identifier leak')
        packets[slot]=pkt
    require({s:r['pending'] for s,r in scores.items() if r['pending']}==au['pending'],'pending fields')
    return rows,scores,packets

def prepare():
    _,scores,packets=load_inputs()
    BASE.mkdir(exist_ok=False)
    key={}
    for i in '12':
        folder=BASE/'reviewers'/i
        folder.mkdir(parents=True)
        lab={secrets.token_hex(12):slot for slot in packets}
        key[i]={a:lab[a] for a in sorted(lab)}
        q={a:packets[s] for a,s in key[i].items()}
        (folder/'packets.json').write_text(json.dumps(q,ensure_ascii=False,sort_keys=True)+'\n')
        shutil.copyfile(RULES,folder/'review.md')
        with (folder/'decisions.csv').open('x',newline='') as f:
            w=csv.writer(f,lineterminator='\n')
            w.writerow(HEADER)
            for a in q:w.writerow([a,'','','','',''])
        with ZipFile(BASE/('review'+i+'.zip'),'x') as z:
            for name in ('review.md','packets.json','decisions.csv'):
                z.writestr(ZipInfo(name),(folder/name).read_bytes(),compress_type=ZIP_DEFLATED)
    require(key['1'].keys().isdisjoint(key['2']),'ID overlap')
    (BASE/'review-key.json').write_text(json.dumps(key,indent=2)+'\n')
    files=sorted(f for f in BASE.rglob('*') if f.is_file())
    (BASE/'packets.sha256').write_text(''.join(digest(f)+'  '+str(f.relative_to(BASE))+'\n' for f in files))
    print(len(packets),Counter(k for s in scores.values() for k in s['pending']))

from phase5_review_pairs import analyze, summarize
import importlib.util
prior=ROOT/'output/phase5_review_separate_20261219'
spec=importlib.util.spec_from_file_location('prior',prior/'checks/compare.py')
pre=importlib.util.module_from_spec(spec)
spec.loader.exec_module(pre)

def check_packets():
    rows, scores, pkts=load_inputs()
    for l in (BASE/'packets.sha256').read_text().splitlines():
        sha,rel=l.split(None,1)
        require(digest(BASE/rel)==sha,rel)
    key=read(BASE/'review-key.json')
    require(set(key)=={'1','2'} and key['1'].keys().isdisjoint(key['2']), 'keys')
    queues={}
    for i in key:
        folder=BASE/'reviewers'/i
        queues[i]=q=read(folder/'packets.json')
        require(len(q)==len(key[i])==len(pkts)==266 and set(key[i].values())==set(pkts),'queue')
        require(q=={a:pkts[s] for a,s in key[i].items()},'wrong content')
        require(digest(folder/'review.md')==digest(RULES),'wrong instructions')
        with ZipFile(BASE/('review'+i+'.zip')) as z:
            require(set(z.namelist())=={'review.md','packets.json','decisions.csv'},'zip members')
            require(all(z.read(n)==(folder/n).read_bytes() for n in z.namelist()),'zip drift')
        with (folder/'decisions.csv').open() as f:
            blank=list(csv.DictReader(f))
        require(len(blank)==len(q) and {r['id'] for r in blank}==set(q) and all(not r[k] for r in blank for k in HEADER[1:]),'form')
    return rows,scores,key,queues

def group_summary(rows,scores):
    groups=[]
    counts=[]
    pair_rows=[]
    weights=[]
    for arm in sorted({r['arm'] for r in rows}):
        joined={}
        for x in rows:
            if x['arm']!=arm:continue
            attrs={k:x[k] for k in ('panel','model','request','state','seed')}
            b,c=x['B_slot'],x['C_slot']
            require(b[:-1]+'C'==c and b not in joined,'pairing')
            joined[b]=dict(scores[x['slot']],**attrs,arm='B',slot=b,actual=x['slot'])
            cv={m:bool(int(x['C_'+m])) for m in METRICS}
            joined[c]=dict(**attrs,arm='C',slot=c,lower=cv,upper=cv)
        pairs=analyze(joined)
        for row in pairs:
            row['arm']=arm
            row['external']=joined[row.pop('B')]['actual']
            for k in list(row):
                if 'B_' in k:
                    row[k.replace('B_','external_')]=row.pop(k)
        pair_rows+=pairs
        for row in summarize(analyze(joined)):
            counts.append(dict(arm=arm,**{k.replace('B_','external_'):v for k,v in row.items()}))
        for panel,model in sorted({(x['panel'],x['model']) for x in rows}):
            sub=[x for x in rows if (x['arm'],x['panel'],x['model'])==(arm,panel,model)]
            require(len(sub)==(27 if panel=='main' else 42),'group size')
            rs=[scores[x['slot']] for x in sub]
            g=dict(panel=panel,model=model,arm=arm,n=len(rs))
            g.update(original_pending=sum(bool(x['pending']) for x in sub),reviewed_pending=sum(bool(r['pending']) for r in rs))
            for k in METRICS:
                g['original_'+k]=pre.show([sum(int(x[side+'_'+k]) for x in sub) for side in ('lower','upper')])
                g['reviewed_'+k]=pre.show(pre.both_bounds(rs,k))
                for ref in ('B','C'):
                    g[ref+'_'+k]=sum(int(x[ref+'_'+k]) for x in sub)
            groups.append(g)
            bc=[(joined[x['B_slot']],joined[x['C_slot']]) for x in sub]
            for metric in ('first','F','citations_ok','Y'):
                for method in ('state','request'):
                    lo,hi=pre.weighted(bc,metric,method)
                    weights.append(dict(panel=panel,model=model,arm=arm,n=len(rs),metric=metric,weight=method,
                        C_minus_external_low_pp=round(lo*100,5),C_minus_external_high_pp=round(hi*100,5)))
    return dict(groups=groups,pair_counts=counts,pair_outcomes=pair_rows,deltas=weights)

def run():
    rows,scores,key,queues=check_packets()
    before=copy.deepcopy(scores)
    votes={i:validate(BASE/'reviewers'/i/'votes.csv',queues[i]) for i in '12'}
    flags=[r for i in '12' for r in pre.sanity(i,votes[i],queues[i])]
    audit=reconcile(scores,key,votes)
    require(len(audit)==len({(r['slot'],r['metric']) for r in audit})==798,'coverage')
    for a in audit:
        k,s=a['metric'],a['slot']
        a['originally_pending']=int(k in before[s]['pending'])
        for name,records in [('original',before),('reviewed',scores)]:
            a[name]=pre.show(pre.interval(records[s],k))
            a[name+'_Y']=pre.show(pre.interval(records[s],'Y'))
        for i in '12':
            a['tools'+i]=votes[i][a['review'+i]]['supporting_tool_ids']
    details=[]
    for x in rows:
        s=x['slot']
        r=scores[s]
        g={k:x[k] for k in ('slot','model','arm','panel','request','state','seed','B_slot','C_slot')}
        for metric in METRICS:
            g['original_'+metric]=pre.show(pre.interval(before[s],metric))
            g['reviewed_'+metric]=pre.show(pre.interval(r,metric))
            g['B_'+metric]=x['B_'+metric]
            g['C_'+metric]=x['C_'+metric]
            require(before[s]['lower'][metric]<=r['lower'][metric]<=r['upper'][metric]<=before[s]['upper'][metric],s)
        g['open']=' '.join(r['pending'])
        details.append(g)
    destination=BASE/'comparison'
    fields=[]
    for metric in FIELDS.values():
        group=[a for a in audit if a['metric']==metric]
        ct=Counter(a['status'] for a in group)
        fields.append(dict(metric=metric,pending=sum(a['originally_pending'] for a in group),
                    yes=sum(a['status']=='agree' and a['vote1']=='1' for a in group),
                    no=sum(a['status']=='agree' and a['vote1']=='0' for a in group),
                    **{k:ct[k] for k in ('agree','disagree','uncertain','fixed','check_fixed')}))
    exceptions=[a for a in audit if a['status'] not in ('agree','fixed')]
    tabs=dict(fields=fields,all_votes=audit,paired_detail=details,**group_summary(rows,scores))
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        out=Path(tmp)/'merged'
        out.mkdir()
        for name,records in tabs.items():writecsv(out/(name+'.csv'),records)
        writecsv(out/'exceptions.csv',exceptions,list(audit[0]))
        writecsv(out/'flags.csv',flags,['reviewer','id','metric','issue'])
        (out/'scores.json').write_text(json.dumps(scores,ensure_ascii=False,sort_keys=True)+'\n')
        if destination.exists():
            require({f.name:digest(f) for f in out.iterdir()}=={f.name:digest(f) for f in destination.iterdir()},'recalculation mismatch')
        else:out.rename(destination)
    print('status',Counter(a['status'] for a in audit),'flags',len(flags),'exceptions',len(exceptions))
    print('Y previously unresolved',Counter(r['reviewed_Y'] for r in details if r['original_Y']=='0–1'))
    for g in tabs['groups']:
        print(*(g[m] for m in ('panel','model','arm','n','reviewed_first','reviewed_F','reviewed_citations_ok','reviewed_Y','C_Y')))
if __name__=='__main__':
    if sys.argv[1:]==['prepare']:prepare()
    elif sys.argv[1:]==['merge']:run()
    elif sys.argv[1:]==['check']:
        rows,scores,key,queues=check_packets()
        print('Registered',len(rows),'per reviewer',len(queues['1']),Counter(m for r in scores.values() for m in r['pending']))
    else:raise SystemExit('Use prepare (new campaign only), check, or merge.')
