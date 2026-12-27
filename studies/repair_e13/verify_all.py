"""Audit E13 and the supplemental fixed-prefix experiment from frozen receipts."""
from pathlib import Path
from collections import defaultdict, Counter
import tempfile, json
from verify import run, check, rows, HERE, digest
import fixed_analysis, report

def verify_matching():
    check('analysis.sha256')
    changes=defaultdict(dict)
    for r in rows(HERE/'analysis/records.csv'):
        changes[r['panel'],r['db'],r['source']][r['model']]=int(r['profile'])-int(r['masked'])
    assert len(changes)==4195
    for panel in ('bird','spider'):
        counts=Counter((d['32B'],d['Gemma31B']) for k,d in changes.items() if k[0]==panel)
        print(panel,'both recovered',counts[1,1],'both lost',counts[-1,-1])
    total=sum(json.loads(p.read_text())['count'] for folder in (HERE/'bird/generation',HERE/'spider/generation',HERE/'fixed')
              for p in folder.glob('*_[0-9].json'))
    assert total==30670,total
    for panel in ('bird','spider'):
        frozen=next(x for x in json.loads((HERE/'prompt_checks.json').read_text()) if x['panel']==panel)
        fixed=json.loads((HERE/'fixed'/f'{panel}_inputs.json').read_text())
        assert fixed['source_sha']==frozen['file_sha']
    original={(x['panel'],x['subset'],x['arm']):x for x in rows(HERE/'analysis/summary.csv')
              if x['task']=='online' and x['model']=='Gemma31B'}
    for z in rows(HERE/'analysis/fixed_summary.csv'):
        if z['review']=='Gemma31B' or z['arm']=='pair_first':
            r=original[z['panel'],z['subset'],z['arm']]
            assert all(z[k]==r[k] for k in ('n','hit','accuracy','mean_sql','mean_tokens'))
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)
        fixed_analysis.analyze_fixed(path)
        for f in path.glob('*.csv'):assert f.read_bytes()==(HERE/'analysis'/f.name).read_bytes(),f.name
        if (HERE/'index.html').exists():
            data=report.pages()
            saved=report.HERE
            try:
                report.HERE=path
                report.to_html(data)
                assert (path/'index.html').read_bytes()==(saved/'index.html').read_bytes()
            finally:report.HERE=saved
    print('PASS: identical original briefs, fixed-prefix totals, regenerated supplement and HTML.')
    print('Total new generations, including fixed-prefix controls:',total)

if __name__=='__main__':
    run()
    verify_matching()
