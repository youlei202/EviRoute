"""Fetch the two pinned models, checking each weight shard against the archived digest."""
import json,sys,hashlib,subprocess,concurrent.futures
from pathlib import Path
models={'8B':('b968826d9c46dd6066d109eabc6255188de91218','weights8.json'),
        '32B':('9216db5781bf21249d130ec9da846c4624c16137','weights32.sha256')}
def fetch(task):
    name,rev,filename,expected=task
    dest=Path('model'+name)/filename
    dest.parent.mkdir(exist_ok=True)
    if not dest.exists():
        url=f'https://huggingface.co/Qwen/Qwen3-{name}/resolve/{rev}/{filename}'
        temp=dest.with_suffix(dest.suffix+'.tmp')
        subprocess.run(['curl','-fsSL','--retry','4','--connect-timeout','20','-o',str(temp),url],check=True)
        temp.rename(dest)
    h=hashlib.sha256()
    with dest.open('rb') as f:
        for chunk in iter(lambda:f.read(1024**2*8),b''):h.update(chunk)
    if expected and h.hexdigest()!=expected:raise ValueError(filename)
    print(h.hexdigest(),dest,flush=True)
def tasks():
    for model,(rev,path) in models.items():
        src=Path(path).read_text()
        files=json.loads(src) if model=='8B' else {k:h for h,k in (v.split() for v in src.splitlines())}
        for filename in ['config.json','model.safetensors.index.json','generation_config.json','tokenizer_config.json','tokenizer.json']:
            files.setdefault(filename,None)
        for k,h in files.items():yield (model,rev,k,h)
if __name__=='__main__':
    with concurrent.futures.ThreadPoolExecutor(12) as ex:list(ex.map(fetch,tasks()))
