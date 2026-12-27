"""Reconstruct the held-out list by traversing the source in one global pass."""
import argparse, ast, gzip, hashlib, json, re, sqlite3, zipfile
from collections import Counter, defaultdict
from pathlib import Path
from contextlib import closing

HERE = Path(__file__).resolve().parent
REPAIRS = ('swap','replacement','imputation','deduplication')
SALT = 'EviRoute-Repair-20261227:'
PINS = {
 'validation.json':'c0fbcfbad99999ec79182679483a32add40b90242850fe2703352bd49b828c9b',
 'db-content.zip':'eae9f9d5fcd76d91f01d6bc80416266c2e01459c04ae4f2491cadae4af497505',
 'ask/results/E014/maps.json':'4f67d2bc9f3c471f72501878a2fbe1fb092493d9ae25f987044097771fdd0e1e',
 'ask/results/E012/reference_audit.json':'cacf2dbe2e3edcac240c4e88b0a9c9666618a94609a85c7377880f1bb25ff05e',
 'ask/scripts/run_e003.py':'44f75f6a242ff79e96236eb560c6edb53d6231dd0e56b6d87b53d4e496cae992',
 'ask/scripts/run_e012.py':'73f70fcdb3135327110bffd24fb62413e12b54d6571f18af8f5f2d13756ebafa',
 'ask/scripts/report_e014.py':'42eab3fab98d2cef8fed800e92d6ebc15bdc15d9d3ec228789e30b49f370956b',
 'ask/a2/relevance.py':'bae8e074e08811c4eb4a8ac99e00d92af1f51e0e0be0609cd0b655980c01277e'}
PROMPTS = '6d03be5a096b80b370a89f2802a1d5feb3532acc6aec93a56f7ed75b30052e48'

def sha(data):
    return hashlib.sha256(data).hexdigest()

def source(root,name):
    blob=(root/name).read_bytes()
    assert sha(blob)==PINS[name],name
    return blob

def lines(path):
    with (gzip.open(path,'rt') if path.suffix=='.gz' else path.open()) as f:
        yield from map(json.loads,f)

def clean(text):
    return ''.join(k for k in text.casefold() if k.isascii() and k.isalnum())

def keys(row):
    db=row['db_id']
    return {('i',row['orig_example_idx']),('q',db,clean(row['question'])),
            *(('s',db,clean(row[q])) for q in ('orig_query','query1','query2'))}

def reconstruct(root):
    data=json.loads(source(root,'validation.json'))
    prior=json.loads(source(root,'ask/results/E014/maps.json'))
    audit=json.loads(source(root,'ask/results/E012/reference_audit.json'))
    active=Counter()
    for entry in audit:
        assert data[entry['id']]['db_id']==entry['db']
        if entry['eligible']:active[entry['id']]+=1
    old=set().union(*(keys(data[row['id']]) for row in prior))
    blocked=old.copy()
    distinct={r['orig_example_idx'] for r in data}
    fresh=[i for i,n in active.items() if n==4 and ('i',data[i]['orig_example_idx']) not in old]
    valid=[i for i in fresh if keys(data[i]).isdisjoint(old)]
    grouped=defaultdict(list)
    for i in sorted(valid,key=lambda j:sha((SALT+str(j)).encode())):
        row=data[i]
        grp=grouped[row['db_id']]
        tokens=keys(row)
        if len(grp)<10 and blocked.isdisjoint(tokens):
            blocked.update(tokens)
            grp.append(i)
    order=[i for name in sorted(grouped) for i in grouped[name]]
    assert len(order)==len(set(order))==171 and len(grouped)==19
    assert len({data[i]['orig_example_idx'] for i in order})==171
    overlaps={'question':0,'source_id':0,'sql':0}
    for i in order:
        match=old & keys(data[i])
        overlaps['question']+=int(any(k[0]=='q' for k in match))
        overlaps['source_id']+=int(any(k[0]=='i' for k in match))
        overlaps['sql']+=int(any(k[0]=='s' for k in match))
    assert not any(overlaps.values())
    tree=ast.parse(source(root,'ask/scripts/run_e003.py'))
    fn=next(k for k in tree.body if isinstance(k,ast.FunctionDef) and k.name=='candidate_prompt')
    lead=next(k.value for k in ast.walk(fn) if isinstance(k,ast.Constant)
              and isinstance(k.value,str) and k.value.endswith('Schema:\n'))
    prompts=[]
    for i in order:
        row=data[i]
        prompt=lead+row['schema_without_content']+'\nQuestion:\n'+row['question']
        prompts.append(json.dumps(dict(id=i,prompt=prompt),ensure_ascii=False)+'\n')
    assert sha(''.join(prompts).encode())==PROMPTS
    result=dict(records=len(data),sources=len(distinct),eligible=sum(x==4 for x in active.values()),
                remaining_after_source=len(fresh),remaining_after_dedup=len(valid),
                selected=len(order),groups={k:len(grouped[k]) for k in sorted(grouped)},overlaps=overlaps,
                ids=order,prompts_sha=PROMPTS)
    return result,{i:data[i] for i in order}

def quote(name):
    return '"'+name.replace('"','""')+'"'

def decode(raw):
    try:return raw.decode()
    except UnicodeDecodeError:return raw

def snapshot(z,row):
    """Deserialize a pristine database, clone the ambiguous field, then vary data in savepoints."""
    name=row['db_id']
    db=sqlite3.connect(':memory:',cached_statements=0)
    db.deserialize(z.read(f'db-content/database/{name}/{name}.sqlite'))
    db.text_factory=decode
    db.execute('PRAGMA trusted_schema = 0')
    db.execute('PRAGMA foreign_keys = 0')
    assert db.execute("SELECT COUNT(*) FROM sqlite_schema WHERE type='trigger'").fetchone()==(0,)
    (table,mapping),=row['extra_map'].items()
    (old,aliases),=mapping.items()
    assert len(aliases)==2
    table=quote(table)
    projection=[]
    for field,*_ in db.execute(f'SELECT name FROM pragma_table_info({table}) ORDER BY cid'):
        if field.casefold()!=old.casefold():projection.append(quote(field))
        else:projection.extend(f'{quote(field)} AS {quote(new)}' for new in aliases)
    db.execute(f'CREATE TABLE guard_copy AS SELECT {", ".join(projection)} FROM {table}')
    db.execute(f'DROP TABLE {table}')
    db.execute(f'ALTER TABLE guard_copy RENAME TO {table}')
    col=quote(aliases[-1])
    seq=((idx,v) for idx,v in db.execute(f'SELECT rowid, {col} FROM {table} ORDER BY rowid')
         if v is not None and type(v)!=bytes)
    i,v=next(seq)
    j,w=next((k,val) for k,val in seq if type(v)==type(val) and val!=v)
    def change(repair):
        if repair=='deduplication':
            db.execute(f'INSERT INTO {table} SELECT * FROM {table} WHERE rowid=?',(i,))
        elif repair=='imputation':
            db.execute(f'UPDATE {table} SET {col}=NULL WHERE rowid=?',(i,))
        elif repair=='replacement':
            db.execute(f'UPDATE {table} SET {col}=(SELECT {col} FROM {table} WHERE rowid=?) WHERE rowid=?',(j,i))
        else:
            assert repair=='swap'
            db.execute(f'UPDATE {table} SET {col}=CASE rowid WHEN ? THEN ? ELSE ? END WHERE rowid IN (?,?)',(i,w,v,i,j))
    return db,change

def canonical(rows):
    return sha(repr(tuple(sorted(tuple((type(x).__name__,repr(x)) for x in r) for r in rows))).encode())

def reference_audit(root,rows,expected):
    source(root,'db-content.zip')
    check={v['id']:v['refs'] for v in json.loads(expected.read_text())}
    assert sorted(rows)==sorted(check)
    n=0
    with zipfile.ZipFile(root/'db-content.zip') as archive:
        for i,row in rows.items():
            db,vary=snapshot(archive,row)
            with closing(db):
                def results():
                    return [canonical(db.execute(row[k]).fetchall()) for k in ('query1','query2')]
                base=results()
                for r in REPAIRS:
                    db.execute('SAVEPOINT version')
                    vary(r)
                    alt=results()
                    db.execute('ROLLBACK TO version')
                    db.execute('RELEASE version')
                    pair=list(map(list,zip(alt,base) if r in ('imputation','deduplication') else zip(base,alt)))
                    assert check[i][r]==pair,(i,r)
                    n+=1
    return n

if __name__=='__main__':
    if not __debug__:raise RuntimeError('Assertions required')
    arg=argparse.ArgumentParser()
    arg.add_argument('refs',type=Path)
    arg.add_argument('--check-eval',type=Path)
    opts=arg.parse_args()
    facts,rows=reconstruct(opts.refs)
    if opts.check_eval:
        out=opts.check_eval
        manifest=json.loads((out/'selection.json').read_text())
        assert facts['ids']==[r['id'] for r in manifest['items']]
        assert facts['prompts_sha']==manifest['prompts_sha']==sha((out/'questions.jsonl').read_bytes())
        assert reference_audit(opts.refs,rows,out/'private_refs.json')==len(rows)*4
    print(json.dumps(facts,indent=2))
