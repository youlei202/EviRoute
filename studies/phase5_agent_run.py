"""Phase 5 Step 4. Host side only. No reference results or grading code."""
import csv
import fcntl
import json
import os
import platform
import sys
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import t893d_method as method
import t893c_infer as transport
from phase5_rq1_infer import PORT, call, sha
from t84 import CFG

ROOT = Path(__file__).resolve().parents[1]
DESIGN = ROOT/'results/studies/phase5_design'
OUT = ROOT/'collection'
DATA = ROOT/'data'
REG = ROOT/'registry.json'
ACTIVE = ROOT/'active'
READ_ONLY = dict(CFG, python_enable_replacements=False)


def load(p):
    return json.loads(p.read_bytes())


def save(path,obj):
    tmp = path.with_suffix('.partial')
    with tmp.open('w') as f:
        json.dump(obj, f, ensure_ascii=False, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    assert not path.exists()
    tmp.rename(path)


def verify():
    if not __debug__:
        raise ValueError('requires assertions')
    assert method.check()=='1e2535ea542e45965f748a9a274e307061040b7c4fa802d4d0344d454b79f06b'
    assert sha(REG.read_bytes())=='df0d6d8b23053f907dac6f36c0b1110ce5cce77de6703e101872a673201cefbf'
    assert sha((DESIGN/'agent.csv').read_bytes())=='8623563a1a6ef4e4bece17778c0034e47fe5bc22321d1ae7b8dd8ebe5c4a9096'
    assert sha((DESIGN/'protocol.json').read_bytes())=='8837bbc2fbf6b9b3a11a8daaab85069123ecafdf4e269b1d2d322a9a2b895dcd'
    protocol = load(DESIGN/'protocol.json')
    for arm in method.ARMS:
        assert sha(method.system(arm).encode()) == protocol['agent']['prompt_sha256'][arm]
    env = dict(cpu=platform.processor(),system=platform.platform(),python=sys.version,
               config=READ_ONLY,command=sys.argv, start=time.time(), method=method.check(),
               files={p.name:sha(p.read_bytes()) for p in (ROOT/'studies').glob('*.py')},
               gpu=subprocess.check_output(['nvidia-smi','--query-gpu=index,name,uuid,driver_version',
                                            '--format=csv'],text=True))
    for model in PORT:
        spec=protocol['models'][model]
        card,=call(model,'/v1/models')['data']
        assert card['id']==model and card['max_model_len']==65536
        path=Path(card['root'])
        assert path.name==spec['revision']
        assert sha((path/'tokenizer.json').read_bytes())==spec['tokenizer_sha256']
        env[model]=dict(root=str(path),server=call(model,'/version'),port=PORT[model],
                        tokenizer=spec['tokenizer_sha256'])
    method.base.CACHE=Path('models').resolve()
    count=method.base.setup()
    inputs=load(REG)
    for state,record in inputs.items():
        path=DATA/(state+'.duckdb')
        assert sha(path.read_bytes())==record['sha256'],state
        with connect(state) as db:
            info=method.visible(db,method.Request(**record['request']))
            assert method.base.digest(info)==record['visible']
    with (DESIGN/'agent.csv').open() as f:
        tasks=list(csv.DictReader(f))
    assert len(tasks)==len({r['slot'] for r in tasks})==552
    assert {(r['state'],r['model'],int(r['seed']),r['arm']) for r in tasks}=={
        (s,m,k,a) for s in inputs for m in method.MODELS for k in method.SEEDS for a in method.ARMS}
    return env,inputs,tasks,count


def connect(state):
    db=duckdb.connect(str(DATA/(state+'.duckdb')),read_only=True,config=READ_ONLY)
    db.execute('SET lock_configuration=true')
    return db


def run_one(task,entry,count):
    slot=task['slot']
    path=OUT/(slot+'.json')
    if path.exists():
        assert load(path)['task']==task
        return
    record=dict(task=task,started=time.time(),turns=[])
    def ask(packet):
        # Only the model body goes to the local endpoint. The ID is host-only.
        turn=dict(address=method.base.digest(packet))
        record['turns'].append(turn)
        result=transport.serve(packet)
        turn['finish']=result['finish']
        return result
    try:
        with connect(task['state']) as db:
            tr=method.investigate(db,method.Request(**entry['request']),arm=task['arm'],
                                 model=task['model'],seed=int(task['seed']),slot=slot,
                                 call=ask,count=count)
            assert tr['input_sha256']==entry['visible']
            record['trace']=tr
    except Exception as exc:
        record['missing']=dict(error=type(exc).__name__,message=str(exc)[:160])
    record['ended']=time.time()
    save(path,record)
    print(slot,len(record['turns']),record.get('missing','done'),flush=True)
    return 'missing' in record


def main():
    os.umask(0o077)
    OUT.mkdir(exist_ok=True)
    latch=ACTIVE.open('a')
    fcntl.flock(latch,fcntl.LOCK_EX|fcntl.LOCK_NB)
    env,inputs,tasks,count=verify()
    print('preflight passed',len(inputs),len(tasks),flush=True)
    if sys.argv[1]=='check':
        return
    assert sys.argv[1]=='run'
    save(OUT/('environment-'+str(time.time_ns())+'.json'),env)
    # Keep each vLLM service at its existing two sequence capacity.
    def dispatch(model):
        todo=[r for r in tasks if r['model']==model]
        with ThreadPoolExecutor(2) as pool:
            pending=[]
            consecutive=0
            for row in todo:
                if len(pending)==2:
                    consecutive=consecutive+1 if pending.pop(0).result() else 0
                    if consecutive>=2:
                        raise RuntimeError('check model service before unsent trials')
                pending.append(pool.submit(run_one,row,inputs[row['state']],count))
            for f in pending:
                f.result()
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(dispatch,PORT))
    print('completed',len(list(OUT.glob('p51-*.json'))),flush=True)


if __name__=='__main__':
    main()
