"""Integrity, public ledgers, SQL and model decisions. All generated files go into a temporary copy."""
from pathlib import Path
import argparse,hashlib,os,shutil,subprocess,sys,tempfile,json
SRC=Path(__file__).resolve().parent
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def run():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--archive',type=Path,default=SRC,help='directory containing the extracted Phase 1 reference results')
    cli.add_argument('--sources',action='store_true',help='fetch pinned public files and repeat SQL checks in a temporary directory')
    cli.add_argument('--duckdb',action='store_true',help='also run the supervisor DuckDB control via uv')
    a=cli.parse_args()
    if not __debug__:raise SystemExit('Use Python without -O')
    archive=a.archive.resolve()
    if not (archive/'behavior'/'output'/'qwen-answers.jsonl').is_file():
        cli.error('Supply the extracted Phase 1 results with --archive DIR. See studies/phase1/README.md.')
    manifest=archive/'SHA256SUMS'
    if manifest.is_file():
        for line in manifest.read_text().splitlines():
            h,n=line.split('  ',1)
            assert sha(archive/n)==h,n
        print('File hashes checked.',flush=True)
    with tempfile.TemporaryDirectory(prefix='eviroute-audit-') as tmp:
        folder=Path(tmp)/'replica'
        # Execute the checked-out scripts. Only read data from the reference archive.
        for root,patterns in [(SRC,('*.py',)),(archive,('*.json','*.jsonl'))]:
            for pattern in patterns:
                for src in root.rglob(pattern):
                    dest=folder/src.relative_to(root)
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(src,dest)
        beh=folder/'behavior'
        dat=folder/'research'
        def check_file(p):
            orig=archive/p.relative_to(folder)
            assert p.read_bytes()==orig.read_bytes(),('different output',p.name)
        def script(path,*args,ref=None):
            cmd=[sys.executable,'-B',str(path),*map(str,args)]
            res=subprocess.run(cmd,cwd=path.parent,check=True,stdout=subprocess.PIPE,encoding='utf-8')
            if ref:assert json.loads(res.stdout)==json.loads(ref.read_text()),ref
        for model in ['qwen','phi']:
            script(beh/'trials.py',model)
            script(beh/'probe.py',model)
        script(folder/'supervisor-behavior.py',ref=folder/'supervisor-behavior.json')
        print('Control actions, measured budgets, F and available Y checked against archived traces.',flush=True)
        for src,output in [('analyze.py','summary.json'),('external_summary.py','external-summary.json'),('menu_summary.py','menu-summary.json')]:
            script(beh/src)
            check_file(beh/output)
        print('Paired comparisons reproduced.',flush=True)
        if a.sources:
            sim=Path(tmp)/'private-simulator.jsonl'
            for prog in ['cases','plans','crosscheck','historic','sensitivity','audit_results']:
                script(dat/(prog+'.py'),*(['--localcases',sim] if prog=='crosscheck' else []))
            for file in ['cases.jsonl','plans.json','query-ledger.jsonl','crosscheck.json','crosscheck-ledger.jsonl','historic.json','sensitivity.json','audit_results.json']:
                check_file(dat/file)
            script(beh/'calibrate.py')
            cmd=[sys.executable,'-B','-c',"import probe,json;assert probe.extremes()==json.loads((probe.P/'ends.json').read_text())"]
            subprocess.run(cmd,cwd=beh,check=True)
            for name in ['extrema','cleanbench']:
                script(folder/('supervisor-'+name+'.py'),ref=folder/('supervisor-'+name+'.json'))
            for model in ['qwen','phi']:
                script(beh/'external.py',model,sim)
                for arm in ['offered','prices','coverage']:
                    script(beh/'opening.py',model,sim,'--arm',arm)
            print('Source records, SQL pricing, repairs and external prompts verified.',flush=True)
        if a.duckdb:
            cmd=['uv','run','--no-project','--python','3.12','--with','duckdb==1.4.3','python','-B','supervisor-datatrace.py']
            current=json.loads(subprocess.check_output(cmd,cwd=folder,encoding='utf-8'))
            reference=json.loads((folder/'supervisor-datatrace.json').read_text())
            reference.pop('release')
            assert current==reference
            print('DuckDB control re-executed.',flush=True)
    print('PASS')
if __name__=='__main__':run()
