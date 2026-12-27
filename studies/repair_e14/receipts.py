"""Standard-library readers for the registered inputs, old decisions and new review shards."""
from pathlib import Path
import csv,gzip,hashlib,json
from collections import Counter

ROOT=Path(__file__).resolve().parent
OLD=ROOT.parent/'repair_e13'
PREV=ROOT.parent/'repair_e12'
MODELS=('32B','Gemma31B')
PANELS=('bird','spider')
GROUPS=[(p,m) for p in PANELS for m in MODELS]
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()
def check(manifest):
    for line in manifest.read_text().splitlines():
        h,f=line.split()
        assert sha(ROOT.parents[1]/f)==h,f
def read(p):
    with (gzip.open(p,'rt') if p.suffix=='.gz' else p.open()) as f:yield from map(json.loads,f)
def tab(p):
    with p.open() as fp:return list(csv.DictReader(fp))
def meta(p):return json.loads(p.read_text())
def old(m):
    assert m in MODELS
    return PREV if m=='32B' else OLD
def base(panel,m):
    src=old(m)/panel
    extras={x['id']:x for x in read(OLD/panel/'qwen_masked.jsonl.gz')} if m=='32B' else {}
    for i,r in enumerate(read(src/f'decisions_{m}.jsonl.gz')):
        assert r['id']==i
        if r['agree'] and m=='32B':
            x=extras.pop(i)
            assert x['db']==r['db']
            step=x['step']
            if step['sql']:
                assert r['observed'].setdefault(step['sql'],x['observed'])==x['observed']
            r['pair']['steps']['masked']=step
        yield r
    assert not extras
def mappings(panel,m):
    stem=ROOT/'inputs'/f'{panel}test_{m}'
    info=meta(stem.with_suffix('.json'))
    manifest=meta(OLD/panel/'manifest.json')
    assert set(manifest['databases']).isdisjoint(manifest['reserved'])
    assert (info['panel'],info['model'],info['n'])==(panel,m,manifest['n'])
    assert info['prefix_sha']==sha(old(m)/panel/f'prefix_{m}.jsonl.gz')
    assert info['mapping_sha']==sha(stem.with_suffix('.jsonl.gz'))
    records=list(read(stem.with_suffix('.jsonl.gz')))
    assert len(records)==info['n']
    expected={}
    for i,x in enumerate(records):
        assert x['id']==i and x['db'] in manifest['databases']
        for k in ('main','pair'):
            if k not in x:
                assert k=='pair'
                continue
            c=x[k]
            assert c['ids']['C']=='frozen'
            audit=int(digest(f'e14-replay|{panel}|{m}|{i}|{k}')[:8],16)%8==0
            assert ('R' in c['ids'])==audit
            names={c['hashes']['C']:'frozen'}
            for arm in ('Q','B'):
                h=c['hashes'][arm]
                key=names.setdefault(h,f'{i}-{k}-{arm}')
                assert c['ids'][arm]==key
                if key!='frozen':assert expected.setdefault(key,h)==h
            if audit:
                assert c['ids']['R']==f'{i}-{k}-R'
                expected[c['ids']['R']]=c['hashes']['C']
            if c['kind'] in ('same','no_probe'):assert c['ids']['Q']=='frozen'
            if c['kind']!='set':assert c['ids']['B']==c['ids']['Q']
            assert all(v<=5300 for v in c['chars'].values())
            if c['kind']=='no_probe':assert not c['logs']
            else:assert set(c['logs'])=={'C','Q'} and not any(g['failed'] for g in c['logs'].values())
    assert len(expected)==info['requests']
    assert sum('pair' in x for x in records)==info['paired']
    assert Counter(k.rsplit('-',1)[1] for k in expected)==info['by_arm']
    return records,info,expected

def generation(panel,m,info,expected):
    n=4 if m=='Gemma31B' else 1
    code=OLD/('infer.py' if m=='Gemma31B' else 'qwen_infer.py')
    keys=list(expected)
    result={}
    for j in range(n):
        stem=ROOT/'generation'/f'{panel}test_{m}_{j}'
        log=meta(stem.with_suffix('.json'))
        assert (log['model'],log['shard'],log['shards'],log['gpu'])==(m,j,n,'NVIDIA B200')
        assert (log['temperature'],log['limit'],log['thinking'],log['seed'])==(0,3072,1536,11)
        assert log['input_sha']==info['file_sha'] and log['output_sha']==sha(stem.with_suffix('.jsonl'))
        assert log['code_sha']==sha(code) and log['prompt_sha']==sha(ROOT.parent/'repair_e11c/prompt.py')
        oldmeta=meta(old(m)/panel/'generation'/f'{panel}review_{m}_0.json')
        assert all(log[k]==oldmeta[k] for k in ('model','vllm','torch','transformers','seed','thinking','temperature','limit','gpu','code_sha','prompt_sha'))
        part=list(read(stem.with_suffix('.jsonl')))
        assert len(part)==log['count']==len(keys[j::n]) and {x['id'] for x in part}==set(keys[j::n])
        for z in part:
            assert z['id'] not in result and 0<=z['output_tokens']<=3072 and z['request_tokens']>0
            result[z['id']]=z
    assert set(result)==set(keys)
    return result

def keys(x):
    return list(dict.fromkeys(t for k in ('main','pair') if k in x for t in x[k]['ids'].values() if t!='frozen'))
def observations(r,z):
    out=dict(r['observed'])
    assert not set(out).intersection(z['extra'])
    for s,info in z['extra'].items():
        assert (info['failure'] is None)==(info['label'] is not None)
        out[s]=info
    return out
