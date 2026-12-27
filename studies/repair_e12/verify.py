"""Offline checks for E12. No external query, model or raw database required."""
from pathlib import Path
import tempfile, hashlib, sys, json, csv, gzip
from collections import Counter
import analyze, sensitivity, robustness
from analyze import HERE, RULES, read
sys.path.insert(0,str(HERE.parent/'repair_literature'))
from selection import choose

def check(p):
    for line in (HERE/p).read_text().splitlines():
        sha,name=line.split()
        assert digest(HERE.parents[1]/name)==sha,name

def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def validate(panel,m,inputs):
    folder=HERE/panel
    def loadfile(name):return list(read(folder/f'{name}_{m}.jsonl.gz'))
    draft=loadfile('prefix')
    rows=loadfile('decisions')
    manifest=json.loads((folder/'manifest.json').read_text())
    assert len(rows)==len(draft)==inputs['n']==manifest['n']
    assert len(set(manifest['source_ids']))==len(rows)
    assert not set(manifest['databases'])&set(manifest['reserved'])
    if panel=='bird':
        assert len(manifest['reserved'])==14 and len(rows)==2048
        assert sum(manifest['reserved'].values())==1829
    else:assert len(rows)==2147
    gen={}
    for kind in ['draft','review']:
        stage={}
        n=3 if m=='32B' else 2
        keys=list(range(len(rows))) if kind=='draft' else [k for r in rows for k in r['request_hash']]
        for j in range(n):
            base=folder/'generation'/f'{panel}{kind}_{m}_{j}'
            meta=json.loads(base.with_suffix('.json').read_text())
            assert (meta['model'],meta['shards'],meta['shard'],meta['temperature'])==(m,n,j,0)
            assert meta['gpu']=='NVIDIA B200' and meta['seed']==11
            assert meta['input_sha']==(manifest['draft'] if kind=='draft' else inputs['file_sha'])
            assert (meta['limit'],meta['thinking'])==((4096,0) if kind=='draft' else (3072,1536))
            assert meta['code_sha']==digest(HERE/'infer.py')
            assert meta['prompt_sha']==digest(HERE.parent/'repair_e11c/prompt.py')
            out=base.with_suffix('.jsonl')
            assert digest(out)==meta['output_sha']
            shard=list(read(out))
            assert {x['id'] for x in shard}==set(keys[j::n]) and len(shard)==len(keys[j::n])==meta['count']
            for row in shard:
                assert row['id'] not in stage and row['output_tokens']<=meta['limit']
                stage[row['id']]=row
        assert len(keys)==len(stage)
        gen[kind]=stage
    assert len(gen['review'])==inputs['prompts']
    for i,(before,r) in enumerate(zip(draft,rows,strict=True)):
        assert before['id']==r['id']==i
        original=gen['draft'][i]
        assert original['sql']==r['raw'] and len(r['raw'])<=4
        assert r['draft_tokens']==[original['request_tokens'],original['output_tokens']]
        for k,v in before.items():
            if k not in ('main','pair','observed'):assert r[k]==v
        for sql,info in before['observed'].items():assert r['observed'][sql]==info
        obs=r['observed']
        for info in obs.values():assert (info['label'] is None)==(info['failure'] is not None)
        outputs=[obs[s]['label'] for s in r['raw']]
        for rule in RULES:
            co,price=choose(rule,r['raw'],outputs,r['weights'])
            assert r['selectors'][rule]==[co[0] if co else None,price] and price<=4
        first=list(dict.fromkeys(r['raw']))[:2]
        same=(len(first)==2 and all(obs[s]['label'] for s in first) and
              len({(obs[s]['label'],obs[s]['cols']) for s in first})==1)
        assert r['agree']==same and bool(r['pair'])==(same and m=='32B')
        for k in ('main','pair'):
            b,c=before[k],r[k]
            if not c:
                assert not b and k=='pair'
                continue
            assert all(c[j]==v for j,v in b.items())
            pre=c['prefix']
            if k=='pair':
                assert pre==first and c['initial']==first[0] and not c['prior'] and len(c['probe'])==1
            else:
                expected=[]
                for s in dict.fromkeys(r['seq']):
                    expected.append(s)
                    if obs[s]['label']:break
                assert pre==expected and c['initial']==next((s for s in pre if obs[s]['label']),None)
                assert len(c['probe'])==int(len(pre)+len(c['prior'])<=2)
            assert c['route']==('joint' if c['signals'] else 'profile')
            assert len(pre)==len(set(pre))
            for arm,step in c['steps'].items():
                a=gen['review'][c['prompts'][arm]]
                sql=step['sql']
                assert (a['sql'],a['action'])==(sql,step['action'])
                assert [a['request_tokens'],a['output_tokens']]==step['tokens']
                assert step['choice']==(sql if sql and obs[sql]['label'] else c['initial'])
                assert step['guarded']==(c['initial'] if step['guard'] else step['choice'])
                if k=='pair':assert step['guard'] is None
                assert len(set(pre+([sql] if sql else [])))+len(c['prior'])+len(c['probe'])<=4
    actual=list(read(HERE/'replay'/f'{panel}_{m}.jsonl.gz'))
    assert [r['id'] for r in actual]==list(range(len(rows)))
    mismatch={k:sum(not x[k] for x in actual) for k in ('label','prompt','cost','route')}
    print(panel,m,len(rows),'requests,',len(gen['review']),'reviews, replay mismatches',mismatch)
    return sum(map(len,gen.values()))

def run():
    check('design.sha256')
    check('dependencies.sha256')
    check('sensitivity.sha256')
    if (HERE/'release.sha256').exists():check('release.sha256')
    for f,h in json.loads((HERE/'blind.json').read_text()).items():assert digest(HERE/f)==h,f
    prompts=json.loads((HERE/'prompt_checks.json').read_text())
    assert {(x['panel'],x['model']) for x in prompts}=={(p,m) for p in ['spider','bird'] for m in ['8B','32B']}
    n=sum(validate(r['panel'],r['model'],r) for r in prompts)
    for r in prompts:
        if r['model']!='32B':continue
        online=list(read(HERE/'replay'/(r['panel']+'_online.jsonl.gz')))
        assert [x['id'] for x in online]==list(range(r['n']))
        assert all(x['sql']<=4 for x in online)
        print(r['panel'],'online',sum(x['eligible'] for x in online),'replay mismatches',
              {k:sum(not x[k] for x in online) for k in ('agreement','prompt','query','label','cost')})
    with tempfile.TemporaryDirectory() as d:
        tmp=Path(d)
        analyze.run(tmp)
        sensitivity.run(tmp)
        robustness.run(tmp)
        for f in tmp.glob('*.csv'):assert f.read_bytes()==(HERE/'analysis'/f.name).read_bytes(),f.name
        if (HERE/'index.html').exists():
            from dashboard import build
            build(tmp,tmp/'index.html')
            assert (tmp/'index.html').read_bytes()==(HERE/'index.html').read_bytes()
    print('PASS',n,'generations. All summary CSVs reproduced.')
if __name__=='__main__':run()
