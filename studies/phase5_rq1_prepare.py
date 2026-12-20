"""Prepare solver-only snapshots and immutable payloads. No model responses or labels."""
import csv
import json
import platform
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import duckdb
import sqlglot
import t84
from t73_replay import quote
from t893b_inputs import ALL, WAREHOUSE, Task, beans, perturbed, warehouse
from t893b_model import make_request

ROOT = Path(__file__).resolve().parents[1]
DESIGN = ROOT / 'results/studies/phase5_design'
OUT = DESIGN.parent / 'phase5_rq1'
LOCAL = ROOT / 'local/phase5_rq1'
CFG = dict(t84.CFG, python_enable_replacements=False)
LOCK = '783eefc9557df2907af16ab3c22e52e3e27165f3de8a991adcbcc7811bfc3bea'


def digest(data):
    return sha256(data).hexdigest()


def read(p):
    return json.loads(p.read_bytes())


def write(p, obj):
    with p.open('x') as f:
        json.dump(obj, f, indent=2, sort_keys=True, allow_nan=False)
        f.write('\n')


def rows(name):
    with (DESIGN / name).open() as f:
        return list(csv.DictReader(f))


def check():
    if not __debug__:
        raise ValueError('run without -O')
    assert sys.version_info[:2] == (3, 12)
    assert (duckdb.__version__, sqlglot.__version__) == ('1.4.3', '30.40.0')
    registry = (DESIGN / 'SHA256SUMS').read_bytes()
    assert digest(registry) == LOCK
    for line in registry.decode().splitlines():
        expected, name = line.split('  ', 1)
        assert digest((ROOT / name).read_bytes()) == expected, name


def connect(path):
    db = duckdb.connect(str(path), read_only=True, config=CFG)
    db.execute('SET lock_configuration=true')
    return db


def task_from(req):
    v = json.loads(req['messages'][1]['content'].rsplit('\n', 1)[1])
    return Task(v['report_sql'], v['upstream'], tuple(v['business_key'])), sorted(v['tables'])


def prepare():
    check()
    OUT.mkdir(exist_ok=True)
    LOCAL.mkdir(exist_ok=True)
    assert not (OUT / 'ready.json').exists()
    protocol = read(DESIGN / 'protocol.json')
    registry = read(DESIGN / 'requests.json')
    states = {r['state']:r for r in rows('inputs.csv')}
    prompts, manifest = {}, {}
    write(OUT / 'environment.json', dict(lock=LOCK, python=sys.version, duckdb=duckdb.__version__,
          sqlglot=sqlglot.__version__, platform=platform.platform(), cpu=platform.processor(),
          command=sys.argv, config=CFG, prepare=digest(Path(__file__).read_bytes())))

    def save(db, name, tasks):
        path = LOCAL / (name + '.duckdb')
        assert not path.exists()
        tables = set()
        for key, task in tasks.items():
            sig, packet, visible = make_request(db, task)
            reg = registry[key]
            assert sig == reg['qwen11_payload_sha256'], (key, sig)
            assert digest(task.text.encode()) == reg['sql_sha256']
            assert task.roster == reg['roster'] and list(task.keys) == reg['keys']
            assert task_from(packet) == (task, visible)
            assert prompts.setdefault(key, packet) == packet
            tables.update(visible)
        assert all(task_from(prompts[k])[1] == sorted(tables) for k in tasks)
        db.execute("ATTACH '" + str(path).replace("'", "''") + "' AS snapshot")
        for table in sorted(tables):
            db.execute(f'CREATE TABLE snapshot.{quote(table)} AS SELECT * FROM {quote(table)}')
        db.execute('DETACH snapshot')
        with connect(path) as ro:
            assert sorted(t[0] for t in ro.execute('show tables').fetchall()) == sorted(tables)
            for k, t in tasks.items():
                assert make_request(ro, t)[1] == prompts[k]
        manifest[name] = dict(requests=list(tasks), sha256=digest(path.read_bytes()))

    for kind in ALL:
        with duckdb.connect(config={**CFG, 'enable_external_access': True}) as db:
            tasks, _ = beans(db) if kind == 'beans' else warehouse(db, kind)
            def register(name, task):
                r = states[name]
                key = r['request']
                assert name in registry[key]['states']
                assert digest(task.text.encode()) == r['sql_sha256']
                save(db, name, {key:task})
            for name, task in tasks.items():
                register(name, task)
            if kind in WAREHOUSE:
                for name, task in perturbed(db, next(iter(tasks.values()))):
                    register(kind + '.' + name, task)
        print(kind, len(manifest), flush=True)
    assert set(states) == set(manifest)
    small = {k:Task(v['visible']['report_sql'], v['roster'], tuple(v['keys']))
             for k,v in registry.items() if v['panel']=='mechanism'}
    with duckdb.connect(config={'threads':1}) as db:
        db.execute('CREATE TABLE b_p(id BIGINT); INSERT INTO b_p VALUES (0),(1)')
        for w in rows('worlds.csv'):
            for b in ('x','y'):
                db.execute(f'CREATE OR REPLACE TABLE b_{b} AS SELECT id FROM b_p, range(3) r(i) '
                           f"WHERE i < CASE id WHEN 0 THEN {int(w[b+'0'])} ELSE {int(w[b+'1'])} END")
            save(db, w['world'], small)
    assert len(manifest) == 279 and prompts.keys() == registry.keys()
    batch = {}
    for r in rows('rq1.csv'):
        if r['method'] == 'strong_single_sql':
            model = r['model']
            batch[r['slot']] = dict(model=model, seed=int(r['seed']),
                messages=prompts[r['request']]['messages'], **protocol['models'][model]['profile'])
    assert len(batch) == 90
    write(OUT / 'snapshots.json', manifest)
    write(OUT / 'prompts.json', prompts)
    write(OUT / 'batch.json', batch)
    write(OUT / 'ready.json', {n:digest((OUT/n).read_bytes()) for n in
          ('environment.json','snapshots.json','prompts.json','batch.json')})
    print('Ready', len(batch))


if __name__ == '__main__':
    prepare()
