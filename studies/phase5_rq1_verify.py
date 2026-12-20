"""Offline audit of preserved first deliveries, state scores and registered tables."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import phase5_rq1_tables as report


def sha(b):
    return sha256(b).hexdigest()


def verify():
    if not __debug__:
        raise ValueError('run without -O')
    root = report.OUT
    load = report.load
    batch = load(root/'batch.json')
    prompts = load(root/'prompts.json')
    spec = load(report.DESIGN/'protocol.json')
    regs = load(report.DESIGN/'requests.json')
    ref = load(root/'reference.json')['states']
    assert len(batch)==90 and len(prompts)==len(ref)==15
    assert sum(len(states) for states in ref.values())==1047
    assert sum(len(r['after']) for states in ref.values() for r in states.values())==3148
    ids = set()
    delivered = load(root/'models-delivery.json')
    scores = load(root/'models-scores.json')
    assert scores.keys()==delivered.keys()==batch.keys()
    for slot,payload in batch.items():
        key = slot.split('-')[2]
        model = payload['model']
        assert slot == f"p51-gen-{key}-{model}-{payload['seed']}"
        assert payload['seed'] in spec['seeds']
        assert payload == dict(model=model,seed=payload['seed'],messages=prompts[key]['messages'],
                               **spec['models'][model]['profile'])
        assert sha(json.dumps(prompts[key],sort_keys=True).encode()) == regs[key]['qwen11_payload_sha256']
        raw = load(root/'remote'/(slot+'.json'))
        sent = load(root/'remote'/(slot+'.sent'))
        assert raw['sha256']==sent['sha256']==sha(json.dumps(payload,sort_keys=True).encode())
        assert raw['model']==model and raw['id'] not in ids and sent['start']<=raw['end']
        ids.add(raw['id'])
        if raw['finish']=='length':
            assert delivered[slot]==dict(failure='truncated')
            assert all(v['flags']==['truncated'] for v in scores[slot].values())
        else:
            assert raw['finish']=='stop' and delivered[slot]==dict(sql=raw['content'])
        for state,r in scores[slot].items():
            expected=ref[key][state]['after']
            assert len(r['values'])==len(expected)
            if not r['flags']:
                assert r['values']==expected
            if 'inventory' in r['flags']:
                import ast
                returned=ast.literal_eval(r['returned'])
                assert set(range(len(expected))) != {x[0] for x in returned}
    with TemporaryDirectory() as tmp:
        report.OUT = Path(tmp)
        try:
            for name in ['reference','row-delivery','row-scores','models-scores']:
                shutil.copyfile(root/(name+'.json'),report.OUT/(name+'.json'))
            report.report()
            for name in ['tables.md','semantic.csv','deliveries.csv']:
                assert (root/name).read_bytes()==(report.OUT/name).read_bytes(),name
        finally:
            report.OUT=root
    print('Verified 90 first responses and rebuilt three result files.')


if __name__=='__main__':
    verify()
