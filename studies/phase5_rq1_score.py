"""One delivery per registration. Execute on every assigned snapshot, no repair."""
from decimal import Decimal
import sys
from pathlib import Path

import duckdb
import sqlglot
import step4_readonly as guard
from t893b_model import query
from phase5_rq1_prepare import (
    DESIGN, LOCAL, OUT, check, connect, digest, json, read, rows, task_from, write
)

guard._NODES |= {'tuple','struct'}
guard._FUNCTIONS |= {'row','struct_pack'}


def value(x):
    if type(x) in (int, float, Decimal) and x >= 0 and x < float('inf') and x == int(x):
        return int(x)
    return None


def grade(result, expected, wide=False):
    count = len(expected)
    if wide:
        if len(result)!=1 or len(result[0])!=2*count:
            return dict(flags=['format'], values=[None]*count)
        result = [(i,*result[0][2*i:2*i+2]) for i in range(count)]
    flags = []
    observed = {}
    if len(result)>100:
        return dict(flags=['format'],values=[None]*count)
    for row in result:
        if len(row)!=3 or any(value(x) is None for x in row):
            flags.append('format')
            if len(row)==3 and value(row[0]) is not None:
                observed[int(row[0])] = None
            continue
        i,m,e = map(int,row)
        if i in observed:
            flags.append('duplicates')
            observed[i] = None
        else:
            observed[i] = [m,e]
    if set(observed)!=set(range(count)):
        flags.append('inventory')
    values = [observed.get(i) for i in range(count)]
    if any(a is not None and a != b for a,b in zip(values,expected,strict=True)):
        flags.append('numeric')
    return dict(flags=list(dict.fromkeys(flags)), values=values)


def solve(db, tables, delivery, expected, wide):
    if delivery.get('failure'):
        return dict(flags=[delivery['failure']],values=[None]*len(expected))
    try:
        result = query(db, tables, delivery['sql'])
    except (duckdb.Error, sqlglot.errors.SqlglotError, guard._Rejected) as e:
        label = 'syntax_or_binding'
        if isinstance(e,guard._Rejected):
            label = 'permission'
        if isinstance(e,duckdb.InterruptException):
            label = 'timeout'
        return dict(flags=[label],detail=str(e)[:260],values=[None]*len(expected))
    rec = grade(result,expected,wide)
    if rec['flags']:
        rec['returned'] = repr(result)[:800]
    return rec


def deliver(r, prompts, batch):
    key, slot = r['request'],r['slot']
    if r['method']=='row':
        task,_ = task_from(prompts[key])
        a = task.compile()
        return dict(sql=a.query('row',None), versions=[digest(a.version(j).encode()) for j in a.plans])
    path = OUT/'remote'/(slot+'.json')
    if not path.exists():
        return dict(failure='missing')
    msg = read(path)
    sent = read(path.with_suffix('.sent'))
    sig = digest(json.dumps(batch[slot],sort_keys=True).encode())
    assert sent['sha256']==msg['sha256']==sig
    if msg.get('error'):
        return dict(failure='missing')
    assert msg['model']==r['model']
    if msg['finish']!='stop':
        return dict(failure='truncated')
    content = msg['content']
    if not isinstance(content,str) or not content.strip() or '<think>' in content or '</think>' in content:
        return dict(failure='format')
    return dict(sql=content)


def run(mode):
    check()
    assert mode in ('row','models')
    for name,sig in read(OUT/'ready.json').items():
        assert digest((OUT/name).read_bytes()) == sig
    batches, prompts = read(OUT/'batch.json'),read(OUT/'prompts.json')
    schedule = [r for r in rows('rq1.csv') if (r['method']=='row')==(mode=='row')]
    assert len(schedule)==(15 if mode=='row' else 90)
    write(OUT/(mode+'-runner.json'),dict(command=sys.argv,sha256=digest(Path(__file__).read_bytes())))
    submissions = {r['slot']:deliver(r,prompts,batches) for r in schedule}
    write(OUT/(mode+'-delivery.json'),submissions)
    reference = read(OUT/'reference.json')
    data = {r['slot']:{} for r in schedule}
    for state, entry in read(OUT/'snapshots.json').items():
        path = LOCAL/(state+'.duckdb')
        assert digest(path.read_bytes()) == entry['sha256']
        with connect(path) as db:
            for r in schedule:
                req, slot = r['request'], r['slot']
                if req not in entry['requests']:
                    continue
                _,tables = task_from(prompts[req])
                assert sorted(x[0] for x in db.execute('show tables').fetchall())==tables
                ref = reference['states'][req][state]['after']
                rec = solve(db,tables,submissions[slot],ref,mode=='row')
                if mode=='row' and reference['versions'][req]!=submissions[slot]['versions']:
                    rec['flags'].insert(0,'inventory')
                data[slot][state]=rec
        if not state.startswith('W') or state.endswith('00'):
            print(mode,state,flush=True)
    for r in schedule:
        assert data[r['slot']].keys() == reference['states'][r['request']].keys()
    write(OUT/(mode+'-scores.json'),data)
    print('slots, fully correct, states:',len(data),
          sum(all(not s['flags'] for s in v.values()) for v in data.values()),sum(map(len,data.values())))


if __name__=='__main__':
    run(sys.argv[1])
