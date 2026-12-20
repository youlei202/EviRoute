"""Separate supplementary campaign. On 2301 run from ~/EviRoute, in the isolated deployment."""
import csv
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import external_agents as ext
import phase5_agent_run as base

ROOT = base.ROOT
DESIGN = ROOT / 'results/studies/external_agents_v1'
REPLIES = ROOT / 'studies/replies'
MODELS = ('Qwen3.6-27B', 'gpt-oss-120b', 'gpt-oss-120b')
sha = base.sha


def schedule():
    with (base.DESIGN/'agent.csv').open() as f:
        rows = [r for r in csv.DictReader(f) if r['arm'] == 'B']
    jobs, totals = [], Counter()
    for row in rows:
        pair = (totals[1]+totals[2])//2
        for a, arm in enumerate(ext.ARMS):
            gpu = 0 if row['model']==MODELS[0] else 1+(pair+a)%2
            assert row['model'] == MODELS[gpu]
            slot = 'x1-' + row['slot'][:-1] + arm
            jobs.append(dict(row, slot=slot, arm=arm, gpu=gpu, lane=totals[gpu] % 2))
            totals[gpu] += 1
    assert totals == {0:138, 1:69, 2:69}
    assert len({r['slot'] for r in jobs}) == 276
    assert Counter((r['panel'], r['arm']) for r in jobs) == {
        (p,a):n for a in ext.ARMS for p,n in [('main',54),('sensitivity',84)]}
    assert {(r['state'],r['model'],int(r['seed']),r['arm']) for r in jobs} == {
        (s,m,k,a) for s in {r['state'] for r in rows} for m in ext.core.MODELS
        for k in ext.core.SEEDS for a in ext.ARMS}
    return jobs


def smoke():
    return [dict(slot=f'probe-{g}-{l}', gpu=g, lane=l, arm=a, state='parcels',
                 model=MODELS[g], seed='11', panel='smoke')
            for g in range(3) for l,a in enumerate(ext.ARMS)]


def path_for(job):
    return ROOT / ('smoke' if job['panel']=='smoke' else 'collection') / (job['slot']+'.json')


def reply_key(job, i):
    name = 'external-v1-{slot}-{arm}-{model}-{seed}-'.format(**job)+str(i)
    return sha(name.encode())


def validate(job, entry):
    rec = base.load(path_for(job))
    assert rec['task'] == job
    trace = rec['trace']
    assert all(trace[k]==job[k] for k in ('slot','model','arm'))
    assert trace['seed']==int(job['seed'])
    if entry:
        assert trace['input_sha256']==entry['visible']
    steps = trace['steps']
    assert 1 <= len(steps) == len(rec['turns']) <= 9
    assert sum(s.get('paid',0) for s in steps) == trace['paid'] <= 8
    assert sum(s['model']['usage']['completion_tokens'] for s in steps)==trace['generated']<=32768
    keys = []
    for i, (turn,step) in enumerate(zip(rec['turns'],steps)):
        key = reply_key(job,i)
        assert (REPLIES/(key+'.started')).exists()
        assert base.load(REPLIES/key)==step['model']
        assert turn['address']==step['model']['address']
        keys.append(key)
    return keys


def one(job, inputs, count):
    dest = path_for(job)
    entry = inputs.get(job['state'])
    if dest.exists():
        validate(job,entry)
        return
    folder = ROOT/'snapshots'/str(job['gpu'])/str(job['lane'])
    folder.mkdir(parents=True,exist_ok=True)
    local = folder/(job['state']+'.duckdb')
    if job['panel']=='smoke':
        req = ext.core.Request('report','SELECT p.depot, p.unit FROM Parcels p INNER JOIN Zones z ON p.zone = z.code',
                               'Parcels',('depot','unit'))
        if not local.exists():
            with duckdb.connect(str(local)) as db:
                db.execute('CREATE TABLE Parcels(depot INT, unit INT, zone INT)')
                db.execute('INSERT INTO Parcels VALUES (1,1,10),(1,2,20),(2,1,10)')
                db.execute('CREATE TABLE Zones(code INT)')
                db.execute('INSERT INTO Zones VALUES (10)')
    else:
        req = ext.core.Request(**entry['request'])
        if not local.exists():
            tmp = local.with_suffix('.copy')
            shutil.copyfile(base.DATA/local.name,tmp)
            assert sha(tmp.read_bytes()) == entry['sha256']
            os.replace(tmp,local)
        assert sha(local.read_bytes()) == entry['sha256']
    rec = dict(task=job, started=time.time(), turns=[])
    def ask(packet):
        i = len(rec['turns'])
        assert sha(packet['slot'].encode()) == reply_key(job,i)
        assert packet['body']['model'] == MODELS[job['gpu']]
        result = base.transport.serve(packet)
        rec['turns'].append(dict(address=ext.core.base.digest(packet),finish=result['finish']))
        return result
    print('start',job['gpu'],job['lane'],job['slot'],flush=True)
    with duckdb.connect(str(local),read_only=True,config=base.READ_ONLY) as db:
        db.execute('SET lock_configuration=true')
        trace = ext.investigate(db,req,arm=job['arm'],model=job['model'],seed=int(job['seed']),
                                slot=job['slot'],call=ask,count=count)
    if entry:
        assert trace['input_sha256']==entry['visible']
    rec.update(trace=trace,ended=time.time())
    base.save(dest,rec)
    validate(job,entry)
    print('done',job['gpu'],job['lane'],job['slot'],len(rec['turns']),trace['stop'],flush=True)


def worker(kind,gpu):
    model = MODELS[gpu]
    base.transport.PORTS[model] = 8101+gpu
    ext.core.base.CACHE = Path('models').resolve()
    count = ext.core.base.setup()
    inputs = base.load(base.REG)
    jobs = smoke() if kind=='smoke' else schedule()
    def lane(n):
        for job in jobs:
            if (job['gpu'],job['lane']) == (gpu,n):
                one(job,inputs,count)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lane,[0,1]))


def check_servers():
    args = []
    for g,pid in enumerate([3373638,3406526,154240]):
        proc = Path('/proc')/str(pid)
        a = (proc/'cmdline').read_bytes().decode().strip('\0').split('\0')
        assert ('CUDA_VISIBLE_DEVICES='+str(g)).encode() in (proc/'environ').read_bytes().split(b'\0')
        i = a.index('--port')+1
        assert int(a[i])==8101+g
        a[i]='PORT'
        args.append(a)
    assert args[1]==args[2]
    m = MODELS[1]
    def identity():
        card, = base.call(m,'/v1/models')['data']
        return [card[k] for k in ('id','root','max_model_len')]+[base.call(m,'/version')]
    primary = identity()
    base.PORT[m] = 8103
    try:
        assert identity()==primary
    finally:
        base.PORT[m] = 8102
    return dict(ports=[8101,8102,8103], models=MODELS, replica_checked=True)


def audit(jobs,inputs):
    keys = set()
    for job in jobs:
        for key in validate(job,inputs.get(job['state'])):
            assert key not in keys
            keys.add(key)
    assert {p.name for p in REPLIES.iterdir()} == keys | {k+'.started' for k in keys}
    assert {p for d in ('collection','smoke') for p in (ROOT/d).glob('*.json')} == {path_for(j) for j in jobs}
    return len(keys)


def main():
    os.umask(0o077)
    if not __debug__:
        raise RuntimeError('assertions required')
    mode = sys.argv[1]
    if mode=='register':
        with (DESIGN/'tasks.json').open('x') as f:
            json.dump(schedule(),f,indent=2)
        return
    assert ROOT.name=='external-agents-v1' and mode in ('check','run','worker')
    assert base.load(DESIGN/'tasks.json')==schedule()
    if mode=='worker':
        fd = int(sys.argv[4])
        assert os.path.samestat(os.fstat(fd),base.ACTIVE.stat())
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        worker(sys.argv[2],int(sys.argv[3]))
        return
    latch = base.ACTIVE.open('a')
    fcntl.flock(latch,fcntl.LOCK_EX|fcntl.LOCK_NB)
    subprocess.run(['sha256sum','--quiet','-c',str(DESIGN/'SHA256SUMS')],cwd=ROOT,check=True)
    env,inputs,_,_ = base.verify()
    env['routes'] = check_servers()
    env['registration'] = sha((DESIGN/'SHA256SUMS').read_bytes())
    print('preflight passed',len(inputs),len(schedule()),env['routes'],flush=True)
    if mode=='check':
        return
    for d in ('collection','smoke','logs'):
        (ROOT/d).mkdir(exist_ok=True)
    base.save(ROOT/'logs'/('environment-'+str(time.time_ns())+'.json'),env)
    for marker in REPLIES.glob('*.started'):
        if not marker.with_suffix('').exists():
            raise RuntimeError('unresolved request '+marker.stem)
    for kind,tasks in [('smoke',smoke()),('run',schedule())]:
        if not all(path_for(j).exists() for j in tasks):
            fd = latch.fileno()
            procs = [subprocess.Popen([sys.executable,'-Bu',__file__,'worker',kind,str(g),str(fd)],
                                      pass_fds=(fd,)) for g in range(3)]
            codes = [p.wait() for p in procs]
            if any(codes):
                raise RuntimeError((kind,codes))
        if kind=='smoke':
            for j in tasks:
                validate(j,None)
            print('six smoke traces validated',flush=True)
        else:
            n = audit(smoke()+tasks,inputs)
            print('audited',len(tasks),'formal + 6 smoke,',n,'total model calls',flush=True)
            files = [path_for(j) for j in tasks+smoke()]
            with (ROOT/'logs'/('checksums-'+str(time.time_ns()))).open('x') as f:
                for p in files:
                    print(sha(p.read_bytes()),' '+str(p.relative_to(ROOT)),file=f)


if __name__=='__main__':
    main()
