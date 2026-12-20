"""Run from ~/EviRoute on 2301. Write once per slot, never retry an ambiguous request."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
PORT = {'Qwen3.6-27B':8101, 'gpt-oss-120b':8102}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def write(name, record):
    with (ROOT/name).open('x') as f:
        json.dump(record, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())


def call(model, path, body=None):
    client = http.client.HTTPConnection('127.0.0.1', PORT[model], timeout=600)
    try:
        key = Path('run/api_key').read_text().strip()
        client.request('GET' if body is None else 'POST', path, body=body,
                       headers={'Authorization':'Bearer '+key, 'Content-Type':'application/json'})
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError('HTTP '+str(response.status))
        return json.load(response)
    finally:
        client.close()


def generate(pair):
    slot, p = pair
    signature = sha(json.dumps(p, sort_keys=True).encode())
    mark = slot+'.sent'
    if (ROOT/mark).exists():
        assert json.loads((ROOT/mark).read_bytes())['sha256'] == signature
        return
    write(mark, dict(sha256=signature, start=time.time()))
    try:
        result = call(p['model'], '/v1/chat/completions', json.dumps(p).encode())
        assert result['model'] == p['model'] and len(result['choices']) == 1
        u = result['usage']
        assert u['total_tokens'] <= 65536 and 0 < u['completion_tokens'] <= 8192
        c = result['choices'][0]
        row = dict(id=result['id'], model=p['model'], usage=u, finish=c['finish_reason'],
                   content=c['message'].get('content'), response_sha256=sha(json.dumps(result,sort_keys=True).encode()))
    except Exception as e:
        row = dict(error=type(e).__name__, detail=str(e)[:80] if type(e)==RuntimeError else '')
    write(slot+'.json', dict(row, sha256=signature, end=time.time()))
    print(slot, row.get('finish',row.get('error')), flush=True)


def main():
    os.umask(0o077)
    assert __debug__
    raw = (ROOT/'batch.json').read_bytes()
    assert sha(raw) == sys.argv[1]
    tasks = json.loads(raw)
    assert len(tasks)==90
    spec = json.loads((ROOT/'protocol.json').read_bytes())
    info = {}
    for name, port in PORT.items():
        m = spec['models'][name]
        card, = call(name, '/v1/models')['data']
        assert card['id']==name and card['max_model_len']==65536
        path = Path(card['root'])
        assert path.name==m['revision']
        assert sha((path/'tokenizer.json').read_bytes())==m['tokenizer_sha256']
        info[name] = dict(port=port, root=str(path), context=card['max_model_len'],
                          tokenizer=m['tokenizer_sha256'], server=call(name, '/version'))
        assert sum(p['model']==name for p in tasks.values())==45
    info.update(batch=sha(raw), script=sha(Path(__file__).read_bytes()), python=sys.version,
                host=platform.platform(), gpu=subprocess.check_output(['nvidia-smi',
                '--query-gpu=index,name,uuid,driver_version','--format=csv'],text=True), command=sys.argv)
    write('host-'+str(time.time_ns())+'.json',info)
    if sys.argv[2] == 'check':
        print(info)
        return
    assert sys.argv[2]=='run'
    with ThreadPoolExecutor(2) as qwen, ThreadPoolExecutor(2) as oss:
        futures = [(qwen if p['model']=='Qwen3.6-27B' else oss).submit(generate, (slot,p))
                   for slot,p in tasks.items()]
        for f in futures:
            f.result()
    print('finished',flush=True)


if __name__=='__main__':
    main()
