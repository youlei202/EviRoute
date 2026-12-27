"""Re-use the AskWise E003 prompt from the hash-locked author file. Never pass SQL or answers."""
import ast, json, hashlib, sys, zipfile
from pathlib import Path
import urllib.request
MAP_SHA='4f67d2bc9f3c471f72501878a2fbe1fb092493d9ae25f987044097771fdd0e1e'
ASK='https://raw.githubusercontent.com/fmh1art/AskWise/fce577f91188c82766def7c7fbe0235dd7fc2818/'
AMB='https://raw.githubusercontent.com/testzer0/AmbiQT/2dd908bd4a7173f98fa6637758f4d41852722a5c/'
SOURCES={'validation.json':(AMB+'benchmark/col-synonyms/validation.json','c0fbcfbad99999ec79182679483a32add40b90242850fe2703352bd49b828c9b'),
         'db-content.zip':(AMB+'db-content.zip','eae9f9d5fcd76d91f01d6bc80416266c2e01459c04ae4f2491cadae4af497505'),
         'ask/results/E014/maps.json':(ASK+'results/E014/maps.json',MAP_SHA),
         'ask/scripts/run_e003.py':(ASK+'scripts/run_e003.py','44f75f6a242ff79e96236eb560c6edb53d6231dd0e56b6d87b53d4e496cae992')}
def sha(b):return hashlib.sha256(b).hexdigest()
def get(folder):
    for f,(url,h) in SOURCES.items():
        dest=folder/f
        if not dest.exists():
            dest.parent.mkdir(parents=True,exist_ok=True)
            with urllib.request.urlopen(url,timeout=120) as conn:data=conn.read(120000000)
            if sha(data)!=h:raise ValueError(f)
            dest.write_bytes(data)
        assert sha(dest.read_bytes())==h,f
    return json.loads((folder/'ask/results/E014/maps.json').read_text())
def prepare(folder,out):
    maps=get(folder)
    data=json.loads((folder/'validation.json').read_text())
    text=(folder/'ask/scripts/run_e003.py').read_text()
    prompt=next(n for n in ast.parse(text).body if isinstance(n,ast.FunctionDef) and n.name=='candidate_prompt')
    lead=max((x.value for x in ast.walk(prompt) if isinstance(x,ast.Constant) and isinstance(x.value,str)),key=len)
    assert lead.endswith('Schema:\n')
    seen=set()
    out.mkdir(exist_ok=True,parents=True)
    with zipfile.ZipFile(folder/'db-content.zip') as archive,(out/'questions.jsonl').open('w') as f:
        for record in maps:
            qid=record['id']
            row=data[qid]
            db=row['db_id']
            assert db==record['db'] and db.isidentifier()
            path=folder/(db+'.sqlite')
            if db not in seen:
                raw=archive.read(f'db-content/database/{db}/{db}.sqlite')
                if not path.exists():path.write_bytes(raw)
                assert path.read_bytes()==raw
                seen.add(db)
            ask=lead+row['schema_without_content']+'\nQuestion:\n'+row['question']
            print(json.dumps(dict(id=qid,prompt=ask),ensure_ascii=False),file=f)
    assert len(seen)==20 and len(maps)==155
if __name__=='__main__':prepare(Path(sys.argv[1]),Path(sys.argv[2]))
