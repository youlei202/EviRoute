"""Pin public BIRD Mini-Dev SQLite seed files. Extract data only, never execute a container."""
import hashlib, json, os, shutil, subprocess, sys, tarfile, urllib.request as web
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
BASE='3036197201/bird-mini-dev-sqlite'
COMMIT='5b256b5a9c17478f06ed6912612e9a14d17065c8'
HERE=Path(__file__).resolve().parent
def sha(f):
    with open(f,'rb') as fp:return hashlib.file_digest(fp,'sha256').hexdigest()
def fetch(dst,url,expected=None,bearer=None):
    if not dst.exists():
        def head():
            return ['--header','Authorization: Bearer '+bearer] if bearer else []
        tmp=dst.with_suffix(dst.suffix+'.partial')
        subprocess.run(['curl','-fsSL','--retry','4','--connect-timeout','20',*head(),url,'-o',str(tmp)],check=True)
        assert not expected or sha(tmp)==expected,str(dst)
        tmp.rename(dst)
    if expected:assert sha(dst)==expected
def load(work):
    work.mkdir(parents=True,exist_ok=True)
    for filename in ['data/mini_dev_sqlite.jsonl','README.md','data/manifest.json']:
        fetch(work/Path(filename).name,'https://huggingface.co/datasets/birdsql/bird_mini_dev/resolve/'+COMMIT+'/'+filename)
    qa=work/'mini_dev_sqlite.jsonl'
    names=sorted({x['db_id'] for x in map(json.loads,qa.open())})
    assert len(names)==11 and all(t.isidentifier() for t in names)
    pins=HERE/'sources.json'
    if pins.exists():
        prior=json.loads(pins.read_text())
        assert prior['data']==sha(qa)
        digests={k:v['manifest'] for k,v in prior['images'].items()}
    else:
        fetch(work/'tags.json','https://hub.docker.com/v2/repositories/'+BASE+'/tags/?page_size=100')
        tags=json.loads((work/'tags.json').read_text())['results']
        digests={db:next(i['digest'] for x in tags if x['name'].startswith('harbor-minidev1024-r1-'+db+'-') for i in x['images'] if i['architecture']=='amd64') for db in names}
    token=json.load(web.urlopen('https://auth.docker.io/token?service=registry.docker.io&scope=repository:'+BASE+':pull'))['token']
    prefix='https://registry-1.docker.io/v2/'+BASE+'/'
    def one(name):
        d=digests[name]
        obj=web.Request(prefix+'manifests/'+d,headers={'Accept':'application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json','Authorization':'Bearer '+token})
        manifest=web.urlopen(obj,timeout=40).read()
        assert 'sha256:'+hashlib.sha256(manifest).hexdigest()==d
        layer=json.loads(manifest)['layers'][-1]
        dg=layer['digest']
        path=work/(name+'.tar.gz')
        fetch(path,prefix+'blobs/'+dg,dg.split(':')[1],token)
        dest=work/'databases'/name/(name+'.sqlite')
        dest.parent.mkdir(exist_ok=True,parents=True)
        if not dest.exists():
            with tarfile.open(path,'r:*') as archive:
                m=archive.getmember('opt/dii/seed.sqlite')
                assert m.isfile() and m.size<8_000_000_000
                with archive.extractfile(m) as fp, dest.with_suffix('.partial').open('wb') as out:
                    shutil.copyfileobj(fp,out)
                dest.with_suffix('.partial').rename(dest)
        print(name,dest.stat().st_size,flush=True)
        return name,dict(manifest=d,layer=dg,db_sha=sha(dest),size=dest.stat().st_size)
    with ThreadPoolExecutor(5) as ex:images=dict(ex.map(one,names))
    result=dict(repository=BASE,commit=COMMIT,images=images,data=sha(qa))
    if pins.exists():assert prior==result
    else:pins.write_text(json.dumps(result,sort_keys=True,indent=2)+'\n')
if __name__=='__main__':load(Path(sys.argv[1]))
