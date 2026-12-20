"""Add one replica to an already-running phase5_agent_resume campaign.

The one existing dispatcher has at most two positions in flight per model.
A slot with an owner record is unavailable to that dispatcher. Publish the
record atomically, then prove there are earlier positions still unclaimed
before sending anything. Only a trace with steps is a completed trial.
"""
import fcntl
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import phase5_agent_run as run
from phase5_agent_resume import turn, REPLIES

MODEL='gpt-oss-120b'
ROOT=run.ROOT
SHARED=run.OUT
AUX=ROOT/'gpu2'
CLAIMS=AUX/'claims'
mutex=threading.Lock()
busy=set()
halt=threading.Event()


def check_replica():
    def proc(pid):
        base=Path('/proc')/str(pid)
        args=(base/'cmdline').read_bytes().decode().strip('\0').split('\0')
        env=(base/'environ').read_bytes().split(b'\0')
        gpu=next(t for t in env if t.startswith(b'CUDA_VISIBLE_DEVICES=')).split(b'=')[1]
        return args,int(gpu)
    replica=int((ROOT/'replica.pid').read_text())
    one,g1=proc(3406526)
    two,g2=proc(replica)
    assert (g1,g2)==(1,2)
    assert one[one.index('--port')+1]=='8102'
    one[one.index('--port')+1]='8103'
    assert one==two and MODEL in two
    original=run.call(MODEL,'/v1/models')['data'][0]
    version=run.call(MODEL,'/version')
    run.PORT[MODEL]=8103
    run.transport.PORTS[MODEL]=8103
    assert run.call(MODEL,'/version')==version
    new=run.call(MODEL,'/v1/models')['data'][0]
    assert all(new[k]==original[k] for k in ['id','root','max_model_len'])
    return dict(primary=3406526,replica=replica,gpu=g2,port=8103,version=version,
                same_args_except_port=True,revision=Path(new['root']).name)


def result(r):
    return SHARED/(r['slot']+'.json')


def uncalled(r):
    key=turn(r,0)
    return not any((REPLIES/(key+ext)).exists() for ext in ('','.started','.tmp'))


def take(tasks):
    with mutex:
        if halt.is_set():
            return None
        # Leave a tail for the original worker and keep well ahead of its queue.
        available=[(i,r) for i,r in enumerate(tasks) if not result(r).exists()]
        if len(available)<14:
            return None
        for i,r in available[8:]:
            state=r['state']
            if state in busy or not uncalled(r):
                continue
            owner=CLAIMS/result(r).name
            data=dict(task=r,status='claimed_not_completed',gpu=2,port=8103,
                      claimed_ns=time.time_ns(),prior_pending=[b['slot'] for _,b in available[:8]])
            run.save(owner,data)
            os.link(owner,result(r))  # cannot replace an existing result
            # Same ordered queue, maximum two outstanding. If more than two
            # earlier slots remain absent, the other dispatcher cannot have
            # passed this slot. Both dispatchers also share atomic turn markers.
            earlier=[b['slot'] for b in tasks[:i] if not result(b).exists() and uncalled(b)]
            assert len(earlier)>2 and uncalled(r)
            run.save(AUX/'proof'/owner.name,dict(earlier=earlier[:4],checked_ns=time.time_ns()))
            busy.add(state)
            return r
    return None


def worker(tasks,inputs,count):
    while not halt.is_set():
        r=take(tasks)
        if r is None:
            return
        try:
            target=result(r)
            owner=CLAIMS/target.name
            assert os.path.samefile(target,owner) and uncalled(r)
            missing=run.run_one(r,inputs[r['state']],count)
            record=run.OUT/target.name
            data=run.load(record)
            assert not missing and data['task']==r and data['trace']['steps']
            assert os.path.samefile(target,owner)
            os.replace(record,target)
        except BaseException:
            halt.set()
            raise
        finally:
            with mutex:
                busy.remove(r['state'])


def main():
    os.umask(0o077)
    latch=(ROOT/'gpu2.lock').open('a')
    fcntl.flock(latch,fcntl.LOCK_EX|fcntl.LOCK_NB)
    assert __debug__
    assert run.sha(Path(run.__file__).read_bytes())=='d9dc28ecbfdcbb10e91682fcf2f1d0c409bb6aca12b2500385415282df1296f6'
    assert run.sha((Path(run.__file__).parent/'phase5_agent_resume.py').read_bytes())=='dd7654ff7cc9b231351f51e92ea979af3a88a4f642ad0ff884c9a7a4dfdf14f5'
    replica=check_replica()
    env,inputs,rows,count=run.verify()
    tasks=[r for r in rows if r['model']==MODEL]
    assert len(tasks)==276
    print(replica,'verified',flush=True)
    if sys.argv[1]=='check':
        return
    assert sys.argv[1]=='run'
    AUX.mkdir()
    run.OUT=AUX/'writing'
    for folder in [CLAIMS,run.OUT,AUX/'proof']:
        folder.mkdir()
    run.save(AUX/'environment.json',dict(env,replica=replica))
    with ThreadPoolExecutor(2) as pool:
        futures=[pool.submit(worker,tasks,inputs,count) for _ in range(2)]
        for f in futures:
            f.result()
    print('replica finished',len(list(CLAIMS.glob('*.json'))),flush=True)


if __name__=='__main__':
    main()
