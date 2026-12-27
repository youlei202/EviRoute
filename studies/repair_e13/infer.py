"""Generate once per distinct input. The GPU workers receive prompts, never references."""
import hashlib, json, os, re, sys, time
from pathlib import Path
from prompt import extract, SYSTEM

os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',TOKENIZERS_PARALLELISM='false',
                  VLLM_USE_V2_MODEL_RUNNER='0',VLLM_NO_USAGE_STATS='1',DO_NOT_TRACK='1',
                  OMP_NUM_THREADS='4',VLLM_WORKER_MULTIPROC_METHOD='spawn')

def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def draft(text):
    try:
        cleaned=re.sub('^\x60\x60\x60(?:json)?|\x60\x60\x60$','',text.strip(),flags=re.I).strip()
        arr=[v['sql'] for v in json.loads(cleaned)['interpretations']]
        if len(arr) in range(1,5) and all(isinstance(q,str) and q.strip() for q in arr):
            return arr,'ok'
    except (ValueError,TypeError,KeyError):pass
    return [],'invalid'

def main(model,shard,n,tasks):
    assert model=='Gemma31B'
    import vllm,torch,transformers
    from vllm import LLM,SamplingParams
    t=time.monotonic()
    llm=LLM(model='model'+model, dtype='bfloat16', trust_remote_code=False, max_model_len=16384,
            gpu_memory_utilization=0.86,max_num_seqs=256,max_num_batched_tokens=16384,
            enforce_eager=True,attention_config=dict(backend="TRITON_ATTN"),reasoning_parser='gemma4',language_model_only=True,
            generation_config='vllm',seed=11,enable_prefix_caching=True)
    tk=llm.get_tokenizer()
    print('READY',round(time.monotonic()-t,1),flush=True)
    for name in tasks:
        review='draft' not in name
        file=Path(name+('_'+model if review else '')+'.jsonl')
        stop=time.monotonic()+3600
        while not file.exists():
            if time.monotonic()>stop or Path('STOP').exists():return
            time.sleep(2)
        out=Path(name+'_'+model+'_'+str(shard))
        if out.with_suffix('.json').exists():
            assert json.loads(out.with_suffix('.json').read_text())['input_sha']==sha(file)
            continue
        rows=list(map(json.loads,file.open()))[shard::n]
        fmt=[]
        limit=3072 if review else 4096
        options=dict(thinking_token_budget=1536) if review else {}
        sampling=SamplingParams(temperature=0,max_tokens=limit,skip_special_tokens=False,stop_token_ids=[106,1],seed=11,**options)
        for row in rows:
            messages=[dict(role='system',content=SYSTEM)] if review else []
            messages.append(dict(role='user',content=row['prompt']))
            s=tk.apply_chat_template(messages,tokenize=False,add_generation_prompt=True,enable_thinking=review)
            fmt.append((row['id'],s))
        fmt.sort(key=lambda t:len(t[1]))
        start=time.monotonic()
        with out.with_suffix('.jsonl').open('w') as f:
            def save(i,action,sql,nin,nout,finish,final):
                print(json.dumps(dict(id=i,action=action,sql=sql,request_tokens=nin,output_tokens=nout,
                      stop=finish,final_sha=hashlib.sha256(final.encode()).hexdigest())),file=f)
            for k in range(0,len(fmt),1024):
                small=[]
                for i,s in fmt[k:k+1024]:
                    if (nt:=len(tk.encode(s,add_special_tokens=False)))>16384-limit:
                        save(i,'overlength',None if review else [],nt,0,'overlength','')
                    else:small.append((i,s))
                inputs=[dict(prompt_token_ids=tk.encode(s,add_special_tokens=False)) for i,s in small]
                assert all(x['prompt_token_ids'][0]==2 and x['prompt_token_ids'][1]!=2 for x in inputs)
                res=llm.generate(inputs,sampling,use_tqdm=False) if small else []
                for (i,s),o in zip(small,res,strict=True):
                    y=o.outputs[0]
                    if review:
                        _,sep,final=y.text.rpartition('<channel|>')
                        final=final.removesuffix('<turn|>').removesuffix('<eos>').strip()
                        sql,action=extract(final) if sep and y.finish_reason=='stop' else (None,'incomplete')
                    else:
                        final=y.text.removesuffix("<turn|>").removesuffix("<eos>").strip()
                        sql,action=draft(final) if y.finish_reason=='stop' else ([], 'limit')
                    save(i,action,sql,len(o.prompt_token_ids),len(y.token_ids),y.finish_reason,final)
                f.flush()
                print(name,k,len(small),round(time.monotonic()-start,1),flush=True)
        meta=dict(model=model,shard=shard,shards=n,count=len(fmt),input_sha=sha(file),output_sha=sha(out.with_suffix('.jsonl')),
                  code_sha=sha(__file__),prompt_sha=sha('prompt.py'),seconds=time.monotonic()-start,limit=limit,
                  thinking=1536 if review else 0,temperature=0,seed=11,vllm=vllm.__version__,torch=torch.__version__,
                  transformers=transformers.__version__,gpu=torch.cuda.get_device_name(0))
        out.with_suffix('.tmp').write_text(json.dumps(meta,indent=2,sort_keys=True)+'\n')
        out.with_suffix('.tmp').replace(out.with_suffix('.json'))
        print('DONE',name,len(fmt),flush=True)
if __name__=='__main__':main(sys.argv[1],int(sys.argv[2]),int(sys.argv[3]),sys.argv[4:])
