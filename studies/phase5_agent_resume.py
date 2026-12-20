"""Resume only positions with no model calls. Serialize use of each DuckDB file."""
from hashlib import sha256
from threading import Lock
from collections import defaultdict
import time
import json
import csv
import os
import fcntl
import sys
import phase5_agent_run as runner

ROOT=runner.ROOT
OUT=runner.OUT
REPLIES=ROOT/'studies/replies'
OLD=ROOT/'precall_failures'
original=runner.run_one
locks={s:Lock() for s in runner.load(runner.REG)}


def isolated(task,entry,count):
    with locks[task['state']]:
        return original(task,entry,count)


def turn(r,i):
    name="t893d-{}-{}-{}-{}-{}".format(r['slot'],r['model'],r['arm'],r['seed'],i)
    return sha256(name.encode()).hexdigest()


def check_calls():
    with (runner.DESIGN/'agent.csv').open() as f:
        rows=list(csv.DictReader(f))
    observed=set()
    pending=[]
    valid=0
    for r in rows:
        path=OUT/(r['slot']+'.json')
        if not path.exists():
            continue
        data=runner.load(path)
        assert data['task']==r
        if 'missing' in data:
            assert not data['turns'] and 'lock_configuration' in data['missing']['message']
            pending.append(path)
            continue
        tr=data['trace']
        assert tr['slot']==r['slot'] and 0<len(tr['steps'])==len(data['turns'])<=9
        for i,step in enumerate(tr['steps']):
            key=turn(r,i)
            assert runner.load(REPLIES/key)==step['model']
            observed.add(key)
        valid+=1
    assert {p.stem for p in REPLIES.glob('*.started')}==observed
    assert {p.name for p in REPLIES.iterdir() if p.suffix!='.started'}==observed
    print('matched',len(observed),'completed',valid,'before transport',len(pending),'remaining',len(rows)-valid,flush=True)
    return pending


if __name__=='__main__':
    os.umask(0o077)
    with runner.ACTIVE.open('a') as latch:
        fcntl.flock(latch,fcntl.LOCK_EX|fcntl.LOCK_NB)
        pending=check_calls()
        if sys.argv[1]=='check':
            sys.exit(0)
        assert sys.argv[1]=='run'
        OLD.mkdir(exist_ok=True)
        for path in pending:
            assert not (OLD/path.name).exists()
            path.rename(OLD/path.name)
    runner.run_one=isolated
    runner.main()
    assert not check_calls()
