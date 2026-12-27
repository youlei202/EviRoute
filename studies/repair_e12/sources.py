"""Fetch pinned public datasets, keeping SQLite images and prompts outside the study."""
from pathlib import Path
import argparse, shutil, subprocess, zipfile
from panels import HERE, draw, checksum, packet

URLS={
  'spider.zip':'https://huggingface.co/datasets/HAL-9001/spider-databases/resolve/4a01bbac6520cd35b216db9e1724e5e1ada60aa4/spider_data.zip',
  'train.jsonl':'https://huggingface.co/datasets/birdsql/bird23-train-filtered/resolve/4068469807b255fcfc0816bdd520946fe460d256/data/train-00000-of-00001.jsonl',
  'train.zip':'https://bird-bench.oss-cn-beijing.aliyuncs.com/train.zip',
}

def fetch(work,cache):
    pins={}
    for name,url in URLS.items():
        dest=(cache if name=='train.zip' else work)/name
        if not dest.exists():
            tmp=dest.with_suffix(dest.suffix+'.partial')
            subprocess.run(['curl','-fsSL','--retry','4',url,'-o',str(tmp)],check=True)
            tmp.replace(dest)
        pins[name]=dict(url=url,sha256=checksum(dest),size=dest.stat().st_size)
    with zipfile.ZipFile(cache/'train.zip') as archive:
        target=cache/'train_databases.zip'
        item='train/train_databases.zip'
        if not target.exists():
            tmp=target.with_suffix('.partial')
            if shutil.disk_usage(cache).free<archive.getinfo(item).file_size+2**30:
                raise RuntimeError('Insufficient space for nested SQLite archive.')
            with archive.open(item) as src,tmp.open('wb') as dst:
                shutil.copyfileobj(src,dst,4*1024**2)
            tmp.replace(target)
    pins['nested']=dict(sha256=checksum(target),size=target.stat().st_size)
    packet(HERE/'sources.json',pins)
    if cache!=work and not (work/target.name).exists():(work/target.name).symlink_to(target)
    take,_=draw(work,'bird')
    names={x['db_id'] for _,x in take}
    with zipfile.ZipFile(target) as z:
        dbs=[x for x in z.infolist() if x.filename.endswith('.sqlite') and Path(x.filename).stem in names and '__MACOSX' not in x.filename]
    print('DBs selected',len(dbs),'size GiB',sum(x.file_size for x in dbs)/2**30,flush=True)
    print('first path',dbs[0].filename)

if __name__=='__main__':
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument('work',type=Path)
    arg.add_argument('--cache',type=Path)
    args=arg.parse_args()
    args.work.mkdir(exist_ok=True,parents=True)
    cache=args.cache or args.work
    cache.mkdir(exist_ok=True,parents=True)
    fetch(args.work.resolve(),cache.resolve())
