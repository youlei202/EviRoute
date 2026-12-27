"""Materialize official plain-test prompts with only schema and original question."""
import ast, hashlib, json, sqlite3, sys, zipfile
from pathlib import Path
from contextlib import closing

HERE=Path(__file__).resolve().parent
S=HERE.parent
sys.path.insert(0,str(S/'quality_b200'))
from inputs import SOURCES, sha
ZIP_SHA='242900cf8e4b92e56c2a44c79749fa71cedb41d0233a694c8baa2f83c73edd36'
COMMIT='ab6325c9b5749f2f3509a1f64299bfa30396e6b0'
def normalize(s):
    return ' '.join(s.casefold().split())
def dbpath(work,name):
    return work/'databases'/name/(name+'.sqlite')
def materialize(work,ref):
    src=work/'KaggleDBQA'
    old='validation.json'
    template='ask/scripts/run_e003.py'
    for k in (old,template):
        assert sha((ref/k).read_bytes())==SOURCES[k][1]
    amb=json.loads((ref/old).read_text())
    fn=next(f for f in ast.parse((ref/template).read_text()).body if isinstance(f,ast.FunctionDef) and f.name=='candidate_prompt')
    lead=max((x.value for x in ast.walk(fn) if isinstance(x,ast.Constant) and isinstance(x.value,str)),key=len)
    assert lead.endswith('Schema:\n')
    tables=src/'KaggleDBQA_tables.json'
    schemas={r['db_id']:r for r in json.loads(tables.read_text())}
    archive=work/'databases.zip'
    assert sha(archive.read_bytes())==ZIP_SHA
    files=sorted((src/'examples').glob('*_test.json'))
    assert len(files)==len(schemas)==8
    manifest=dict(upstream=COMMIT,databases_zip=ZIP_SHA,tables_sha=sha(tables.read_bytes()),
                  prompt_source=SOURCES[template][1],ambiqt_sha=SOURCES[old][1],dbs={})
    public=[]; refsql=[]; prompts=[]
    with zipfile.ZipFile(archive) as z:
        for path in files:
            name=path.stem[:-5]
            assert name.isidentifier()
            spec=schemas[name]
            db=dbpath(work,name)
            member=str(db.relative_to(work))
            content=z.read(member)
            if not db.exists():
                db.parent.mkdir(exist_ok=True,parents=True)
                db.write_bytes(content)
            assert sha(db.read_bytes())==sha(content)
            del content
            parts=[]
            with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True)) as cx:
                for j,t in enumerate(spec['table_names_original']):
                    names=[c for k,c in spec['column_names_original'] if k==j]
                    actual=[v[0] for v in cx.execute("select name from pragma_table_info(?)",(t,))]
                    assert set(names)==set(actual) and len(actual)==len(names),(name,t)
                    parts.append(t+' : '+' , '.join(names))
            schema='  | '.join(parts)
            items=json.loads(path.read_text())
            manifest['dbs'][name]=dict(n=len(items),db_sha=sha(db.read_bytes()),test_sha=sha(path.read_bytes()),
                schema_sha=sha(schema.encode()),tables=len(parts))
            for j,item in enumerate(items):
                assert item['db_id']==name
                i=len(public)
                q=item['question']
                public.append(dict(id=i,db=name,index=j,question=q,schema=schema))
                prompts.append(dict(id=i,prompt=lead+schema+'\nQuestion:\n'+q))
                refsql.append(dict(id=i,db=name,query=item['query']))
    keys={normalize(r['question']) for r in public}
    dbs={normalize(r['db']) for r in public}
    assert len(public)==len(keys)==185
    assert keys.isdisjoint(normalize(x['question']) for x in amb)
    assert dbs.isdisjoint(normalize(x['db_id']) for x in amb)
    manifest.update(n=len(keys),old_dbs=len(set(i['db_id'] for i in amb)),question_overlap=0,db_name_overlap=0)
    for k,rows in [('public',public),('prompts',prompts),('refsql',refsql)]:
        path=work/(k+'.jsonl')
        path.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows))
        manifest[k+'_sha']=sha(path.read_bytes())
    frozen=HERE/'workload.json'
    if frozen.exists():
        assert json.loads(frozen.read_text())==manifest
    else:
        frozen.write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n')
    print(manifest['n'],manifest['prompts_sha'])
if __name__=='__main__':materialize(*map(Path,sys.argv[1:]))
