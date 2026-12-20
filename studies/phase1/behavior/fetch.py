"""Fetch an exact public model snapshot from Hugging Face without executing repository code."""
import os, json, concurrent.futures, urllib.request, subprocess, hashlib, sys, pathlib, time
P=pathlib.Path
name=sys.argv[1]
dst=P(sys.argv[2])/name.split('/')[-1]
dst.mkdir(parents=True,exist_ok=True)
model,rev=name.split('@')
with urllib.request.urlopen(f'https://huggingface.co/api/models/{model}/revision/{rev}?blobs=true',timeout=30) as res:
    spec=json.load(res)
assert spec['sha']==rev and spec['gated'] is False
base=f'https://huggingface.co/{model}/resolve/{rev}/'
def get(it):
    n=it['rfilename']
    if '/' in n or (not n.startswith('model-') and n not in {'config.json','generation_config.json','tokenizer_config.json','tokenizer.json','merges.txt','vocab.json','special_tokens_map.json','tokenizer.model','chat_template.jinja','model.safetensors.index.json','model.safetensors','added_tokens.json'}):return
    f=dst/n
    if not f.exists() or f.stat().st_size!=it['size']:
        print('Start',n,it['size'],flush=True)
        a=subprocess.run(['curl','-fsSL','--retry','4','--retry-delay','2','--connect-timeout','20','--speed-limit','4096','--speed-time','60','-C','-','-o',str(f),base+n+'?download=true','-w','%{response_code} %{size_download}B %{speed_download}B/s'],capture_output=True,text=True)
        print(n,a.returncode,a.stdout,a.stderr[:170],flush=True)
        a.check_returncode()
    assert f.stat().st_size==it['size'], (n, f.stat().st_size)
    if 'lfs' in it:
        with f.open('rb') as fi:
            h=hashlib.sha256()
            for chunk in iter(lambda:fi.read(4194304),b''): h.update(chunk)
        assert h.hexdigest()==it['lfs']['sha256']
    else:
        assert hashlib.sha1(f'blob {it["size"]}\0'.encode()+f.read_bytes()).hexdigest()==it['blobId']
    print('ok',n,flush=True)
with concurrent.futures.ThreadPoolExecutor(5) as pool:list(pool.map(get,spec['siblings']))
print('snapshot',dst,flush=True)
