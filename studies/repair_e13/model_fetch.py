"""Fetch a pinned HF snapshot into the worker's private directory, verifying all bytes."""
import json, os, hashlib, subprocess, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

def download(directory, filename, info, base):
    dest=directory/filename
    partial=dest.with_suffix(dest.suffix+'.tmp')
    if not dest.exists():
        with partial.open('wb') as f:f.truncate(info['size'])
        def get(start):
            end=min(start+256*1024**2,info['size'])-1
            url=base+filename
            for k in range(5):
                cmd=['curl','-fsSL','--connect-timeout','20','--max-time','240']
                if start or end+1 < info['size']:cmd+=['-r',f'{start}-{end}']
                with subprocess.Popen(cmd+[url],stdout=subprocess.PIPE) as p,partial.open('r+b') as out:
                    out.seek(start)
                    n=0
                    while block:=p.stdout.read(4*1024**2):
                        n+=len(block)
                        if n>end-start+1:
                            p.kill()
                            raise ValueError(f'Range not supported for {filename}')
                        out.write(block)
                    if p.wait()==0 and n==end-start+1:return
                time.sleep(2+k)
            raise RuntimeError((filename,start))
        with ThreadPoolExecutor(12) as ex:
            tasks=[ex.submit(get,i) for i in range(0,info['size'],256*1024**2)]
            for j,task in enumerate(as_completed(tasks),1):
                task.result()
                if j%20==0:print(filename,j,len(tasks),flush=True)
        assert partial.stat().st_size==info['size']
    path=dest if dest.exists() else partial
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(8*1024**2),b''):h.update(chunk)
    if info.get('sha256'):assert h.hexdigest()==info['sha256'],filename
    else:assert hashlib.sha1(f"blob {info['size']}\0".encode()+path.read_bytes()).hexdigest()==info['git'],filename
    if not dest.exists():partial.rename(dest)
    print(h.hexdigest(),dest,flush=True)

if __name__=='__main__':
    m=json.load(open('model.json'))
    directory=Path('modelGemma31B')
    directory.mkdir(exist_ok=True)
    for k,v in sorted(m['files'].items(),key=lambda x:x[1]['size']):
        download(directory,k,v,f"https://huggingface.co/{m['repo']}/resolve/{m['revision']}/")
