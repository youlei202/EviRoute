"""Offline review of Table 5. Never changes the frozen run or fills in a reviewer's votes."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import tempfile
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'results/studies/phase5_agent'
DEST = SOURCE.parent / 'phase5_review'
HEADER = ['id','first','F','cited','supporting_tool_ids','reason']
FIELDS = {'first':'first', 'F':'F', 'cited':'citations_ok'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def csv_rows(text):
    reader = csv.DictReader(io.StringIO(text, newline=''), strict=True)
    require(reader.fieldnames == HEADER, 'Wrong header')
    for row in reader:
        require(None not in row and None not in row.values(), 'Wrong field count')
        yield {k:v.strip() for k,v in row.items()}


def load():
    for line in (SOURCE/'SHA256SUMS').read_text().splitlines():
        expected, path = line.split('  ',1)
        require(digest(ROOT/path) == expected, f'Changed frozen file {path}')
    scores = read(SOURCE/'scores.json')
    keys = read(SOURCE/'review-key.json')
    pending = {s for s,r in scores.items() if r['pending']}
    require(len(scores)==552 and len(pending)==235, 'Unexpected trial count')
    require(set(keys)=={'1','2'} and keys['1'].keys().isdisjoint(keys['2']), 'Queue IDs overlap')
    queues = {}
    indexed = {}
    for i, mapping in keys.items():
        folder = SOURCE/('review'+i)
        packets = read(folder/'packets.json')
        require(len(mapping)==len(pending) and set(mapping.values())==pending
                and mapping.keys()==packets.keys(), 'Incomplete mapping')
        blank = list(csv_rows((folder/'decisions.csv').read_text()))
        require(len(blank)==len(mapping) and {r['id'] for r in blank}==mapping.keys()
                and all(not any(r[x] for x in HEADER[1:]) for r in blank), 'Invalid blank form')
        for anon, pkt in packets.items():
            require(set(pkt)=={'report','observations','citations'}
                    and set(pkt['report'])=={'business_key','upstream','report_sql','tables'}
                    and all(set(x)=={'id','sql','result'} for x in pkt['observations']), 'Unexpected fields')
            require(indexed.setdefault(mapping[anon],pkt)==pkt, 'Unequal packets')
        queues[i]=packets
    return scores,keys,queues


def prepare():
    scores,keys,queues=load()
    DEST.mkdir(exist_ok=True)
    for i in keys:
        data = {'review.md':(SOURCE/'review.md').read_bytes()}
        for name in ('packets.json','decisions.csv'):
            data[name]=(SOURCE/('review'+i)/name).read_bytes()
        path=DEST/('review'+i+'.zip')
        if not path.exists():
            with ZipFile(path,'x') as z:
                for name,content in data.items():
                    z.writestr(ZipInfo(name),content,compress_type=ZIP_DEFLATED)
        with ZipFile(path) as z:
            require(z.namelist()==list(data) and all(z.read(k)==v for k,v in data.items()),'Bad zip')
        print(path.name,len(queues[i]),digest(path))
    print('Pending fields', {m:sum(m in r['pending'] for r in scores.values())
                             for m in [*FIELDS.values(),'Y']})


def validate(path,packets):
    rows={}
    for r in csv_rows(path.read_text(encoding='utf-8-sig')):
        ident=r['id']
        require(ident in packets and ident not in rows, f'Wrong queue or duplicate {ident}')
        pkt=packets[ident]
        ok={x['id'] for x in pkt['observations'] if x['result']['ok']}
        refs=pkt['citations']
        require(r['reason'] and all(r[k] in ('0','1','?') for k in FIELDS),f'Incomplete {ident}')
        ids=r['supporting_tool_ids']
        if ids in ('','-','无'):
            ids=[]
        else:
            require(re.fullmatch(r'[1-9]\d*(?:[,，;、\s]+[1-9]\d*)*',ids),f'Bad tool list {ident}')
            ids=list(map(int,re.findall(r'\d+',ids)))
        require(len(ids)==len(set(ids)) and set(ids)<=ok,f'Invalid tool reference {ident}')
        if r['F']=='0':
            require(r['first']==r['cited']=='0',f'Inconsistent negative F {ident}')
        if r['first']=='1':
            require(1 in ids and r['F']=='1',f'First call unsupported {ident}')
        if r['cited']=='1':
            require(refs and len(set(refs))==len(refs) and set(refs)<=ok
                    and set(ids).intersection(refs) and r['F']=='1',f'Citation unsupported {ident}')
        if r['F']=='1':
            require(ids,f'No evidence IDs {ident}')
        rows[ident]=r
    require(rows.keys()==packets.keys(),f'Expected {len(packets)} records, received {len(rows)}')
    return rows


def reconcile(scores,keys,votes):
    by_slot={i:{s:votes[i][a] for a,s in group.items()} for i,group in keys.items()}
    audit=[]
    for slot,r in scores.items():
        if not r['pending']:
            continue
        a,b=[by_slot[i][slot] for i in '12']
        r['review_ids']=[a['id'],b['id']]
        for col,field in FIELDS.items():
            x,y=a[col],b[col]
            pending=field in r['pending']
            outcome='fixed'
            if pending:
                if '?' in (x,y):
                    outcome='uncertain'
                elif x!=y:
                    outcome='disagree'
                else:
                    outcome='agree'
                    r['lower'][field]=r['upper'][field]=bool(int(x))
            elif any(v!='?' and int(v)!=r['lower'][field] for v in (x,y)):
                outcome='check_fixed'
            audit.append(dict(slot=slot,metric=field,review1=a['id'],review2=b['id'],
                              vote1=x,vote2=y,status=outcome,reason1=a['reason'],reason2=b['reason']))
        for side in ('lower','upper'):
            vals=r[side]
            require(vals['F'] or not (vals['first'] or vals['citations_ok']),f'Inconsistent evidence {slot}')
            vals['Y']=bool(vals['decision_ok'] and vals['valid_ok'] and vals['citations_ok'])
        r['pending']=[m for m in r['pending'] if r['lower'][m]!=r['upper'][m]]
    return audit


def merge(paths,output):
    from phase5_agent_tables import produce,tab
    scores,keys,queues=load()
    votes={i:validate(p,queues[i]) for i,p in paths.items()}
    audit=reconcile(scores,keys,votes)
    require(not output.exists(), 'Choose a new results directory')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        out=Path(tmp)/'merged'
        out.mkdir()
        for i,p in paths.items():
            (out/('votes'+i+'.csv')).write_bytes(p.read_bytes())
        tab(out/'audit.csv',list(audit[0]),audit)
        tab(out/'exceptions.csv',list(audit[0]),[x for x in audit if x['status'] not in ('agree','fixed')])
        (out/'scores.json').write_text(json.dumps(scores,ensure_ascii=False,sort_keys=True)+'\n')
        produce(out,scores)
        table=out/'tables.md'
        table.write_text(table.read_text().replace('机械核验下界和允许未决项通过的上界，尚待两份独立复核',
            '两份匿名复核后仍未决项分别按失败与通过计算的上下界').replace('等价证据的暂定范围','等价证据复核结果'))
        out.rename(output)
    print('Unresolved trials',sum(bool(x['pending']) for x in scores.values()))
    print('Inspect exceptions.csv before using the results.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    sub.add_parser('prepare')
    run=sub.add_parser('merge')
    run.add_argument('review1',type=Path)
    run.add_argument('review2',type=Path)
    run.add_argument('output',type=Path)
    args=parser.parse_args()
    if args.action=='prepare':
        prepare()
    else:
        merge({'1':args.review1,'2':args.review2},args.output)
