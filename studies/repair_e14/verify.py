"""Offline cross-checks for the main and supporting analyses."""
from pathlib import Path
import tempfile,sys
from collections import Counter
from receipts import ROOT,OLD,PREV,GROUPS,check,sha,tab,read,meta,digest,base,keys,mappings,generation
import coverage as capacity
from audit import identity
import score
import supplement

def review_replay():
    total=0
    for p,m in GROUPS:
        maps,info,wanted=mappings(p,m)
        gen=generation(p,m,info,wanted)
        issued={(r['id'],digest(gen[k]['sql'])) for r in maps for k in keys(r) if gen[k]['sql']}
        loc=ROOT/'replay'/f'{p}_{m}'
        audit=list(read(loc.with_suffix('.jsonl.gz')))
        assert {(r['id'],r['sql_sha']) for r in audit}==issued and len(audit)==len(issued)
        drift={r['id'] for r in audit if not all(r[k] for k in ('same','same_order','same_failure','same_width'))}
        low=meta(loc.with_suffix('.json'))
        assert {r['id'] for r in low}==drift
        assert {(r['id'],r['sql_sha']) for r in low}=={(i,s) for i,s in issued if i in drift}
        print(p,m,len(issued),'proposal checks',len(drift),'parallel replay differences',
              sum(not v['same'] for v in low),'persistent label changes')
        total+=len(issued)
    print(total,'distinct proposal receipts verified')

def validate_tables(path):
    def index(rows,keys):
        result={tuple(r[k] for k in keys):r for r in rows}
        assert len(result)==len(rows)
        return result
    key=('panel','model','task','subset','arm')
    summaries=index(tab(path/'summary.csv'),key)
    old=index(tab(OLD/'analysis'/'summary.csv'),key)
    n=0
    for ix,r in summaries.items():
        assert int(r['max_sql'])<=4 and sum(int(r[k]) for k in ('hit','wrong','no_output','unknown'))==int(r['n'])
        arm=({'C':'profile','I':'incumbent','M':'masked','safe_C':'safe_profile'} if ix[2]=='main'
            else {'C':'pair_profile','I':'pair_first','M':'pair_masked'}).get(ix[-1])
        if not arm:continue
        origin=old[(*ix[:-1],arm)]
        for col in r:
            if col=='arm' or ('C' in ix[-1] and col in ('rows','ticks','failed')):continue
            assert r[col]==origin[col],(ix,col,r[col],origin[col])
        n+=1
    print(n,'existing summary rows checked against E13')
    records=tab(path/'records.csv')
    prior=index(tab(OLD/'analysis'/'records.csv'),('panel','model','id'))
    stats=Counter()
    for r in records:
        x=prior[r['panel'],r['model'],r['id']]
        if r['task']=='main':
            assert (r['I'],r['C'],r['M'],r['safe_C'])==(x['incumbent'],x['profile'],x['masked'],x['safe_profile'])
        else:
            assert x['agree']=='1' and (r['I'],r['C'],r['M'])==(x['pair_first'],x['pair_profile'],x['pair_masked'])
        if r['kind']!='set':assert r['Q']==r['B']
        if r['kind'] in ('no_probe','same'):assert r['C']==r['Q']
        if r['early']=='1':assert r['safe_C']==r['safe_Q']==r['safe_B']==r['I']
        stats[r['task']]+=1
    assert stats==Counter(main=8390,online=4721)
    contrasts=index(tab(path/'contrasts.csv'),key+('base',))
    for ix,r in contrasts.items():
        assert int(r['after'])-int(r['before'])==int(r['gain'])-int(r['loss'])
        assert int(r['after'])==int(summaries[ix[:-1]]['hit'])
        assert int(r['before'])==int(summaries[(*ix[:-2],ix[-1])]['hit'])
    for row in tab(path/'structure.csv'):
        p='safe_' if row['safe']=='1' else ''
        ix=tuple(row[k] for k in key[:-1])
        assert int(row['n'])==sum(int(row[k]) for k in ('no_probe','same','order_only','changed_set'))
        assert int(row['net'])==int(row['order_net'])+int(row['set_net'])
        assert int(row['set_gain'])<=int(row['max_recoverable'])<=int(row['active_set'])<=int(row['changed_set'])
        for metric,a,b in [('net','C','Q'),('order_net','C','B'),('set_net','B','Q')]:
            co=contrasts[ix+(p+a,p+b)]
            assert int(row[metric])==int(co['after'])-int(co['before'])
    print('Checked E14 rows',dict(stats),'contrasts',len(contrasts))

def run():
    assert __debug__
    for f in ('predictions','analysis','protocol','prompts','inputs','exec','dimensions'):check(ROOT/f'{f}.sha256')
    if (ROOT/'release.sha256').exists():check(ROOT/'release.sha256')
    score.validate()
    print("Question-only input checks across repeated requests",identity())
    review_replay()
    with tempfile.TemporaryDirectory() as work:
        path=Path(work)
        score.run(path)
        capacity.evaluate(path)
        supplement.run(path)
        assert sorted(f.name for f in path.glob('*.csv'))==sorted(f.name for f in (ROOT/'analysis').glob('*.csv'))
        for f in path.glob('*.csv'):assert f.read_bytes()==(ROOT/'analysis'/f.name).read_bytes(),f.name
        validate_tables(path)
        if (ROOT/'index.html').exists():
            import importlib.util
            spec=importlib.util.spec_from_file_location('e14_report',ROOT/'report.py')
            report=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(report)
            data=report.pages()
            report.HERE=path
            report.to_html(data)
            assert (path/'index.html').read_bytes()==(ROOT/'index.html').read_bytes()
    print('PASS. Frozen decisions reproduce all CSVs and HTML.')
if __name__=='__main__':run()
