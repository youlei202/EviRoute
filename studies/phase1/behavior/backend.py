"""Logit-constrained action choice. Frozen answer files can be replayed with plain Python."""
from pathlib import Path
import hashlib, json, string, sys, time
P=Path(__file__).resolve().parent
MODELS={'qwen':'Qwen/Qwen3-4B-Instruct-2507@cdbee75f17c01a7cc42f958dc650907174af0554',
        'phi':'microsoft/phi-4@2db69c1c3e91a05d2c64a3185acfbaf36f744e25'}
ABC=string.ascii_uppercase

def js(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'),allow_nan=False)

def digest(obj):
    return hashlib.sha256(js(obj).encode()).hexdigest()

def lines(path):
    if path.exists():
        for line in path.read_text().splitlines():
            yield json.loads(line)

class LocalModel:
    """All requests are (system, public user text, menu length), with 0 for free JSON."""
    def __init__(self,alias,out,models=None,dump=False):
        self.alias=alias
        self.out=out
        self.path=out/(alias+'-answers.jsonl')
        self.used=set()
        self.dump=dump
        self.db={}
        for rec in lines(self.path):
            key=rec["hash"]
            assert key not in self.db
            self.db[key]=rec
        self.live=models is not None
        if not self.live:return
        import torch, transformers
        self.torch=torch
        loc=models/MODELS[alias].split('/')[1]
        assert torch.cuda.is_available()
        self.tk=transformers.AutoTokenizer.from_pretrained(loc,local_files_only=True,trust_remote_code=False,padding_side="left")
        if self.tk.pad_token is None:self.tk.pad_token=self.tk.eos_token
        self.tk.padding_side="left"
        self.ids=[]
        for c in ABC:
            ids=self.tk.encode(c,add_special_tokens=False)
            assert len(ids)==1 and self.tk.decode(ids)==c
            self.ids.extend(ids)
        self.model=transformers.AutoModelForCausalLM.from_pretrained(
            loc,local_files_only=True,trust_remote_code=False,dtype=torch.bfloat16,
            device_map={'':0},attn_implementation='sdpa').eval()
        self.meta={'repo':MODELS[alias],'python':sys.version.split()[0],'torch':torch.__version__,
              'transformers':transformers.__version__,'device':torch.cuda.get_device_name(0),
              'dtype':'bfloat16','attention':'sdpa','max_new_tokens':112,
              'template_sha256':digest(self.tk.chat_template),'legal_letter_token_ids':self.ids,
              'pad':self.tk.pad_token_id,'generation_eos':self.model.generation_config.eos_token_id}
        self.save()
        print(self.meta,flush=True)

    def save(self):
        if self.live:
            self.meta['max_memory_allocated']=self.torch.cuda.max_memory_allocated()
            (self.out/(self.alias+'-environment.json')).write_text(json.dumps(self.meta,indent=2)+'\n')

    def infer(self,group):
        torch=self.torch
        prompts=[self.tk.apply_chat_template([dict(role='system',content=s),dict(role='user',content=u)],
                    tokenize=False,add_generation_prompt=True) for s,u,n in group]
        enc=self.tk(prompts,return_tensors='pt',padding=True,add_special_tokens=False).to('cuda:0')
        am=enc['attention_mask']
        length=enc['input_ids'].shape[1]
        assert length+112<=self.model.config.max_position_embeddings
        lens=am.sum(-1).tolist()
        with torch.inference_mode():
            if group[0][-1]:
                y=self.model(**enc,position_ids=(am.cumsum(1)-1).clamp(min=0),use_cache=False,
                             logits_to_keep=1).logits[:,-1,:]
                letters=y[:,self.ids].float().cpu().tolist()
                unrestricted=y.argmax(-1).tolist()
                return [dict(hash=digest(z),tokens=l,logits=t[:z[2]],argmax_id=v) for z,l,t,v in zip(group,lens,letters,unrestricted)]
            out=self.model.generate(**enc,do_sample=False,max_new_tokens=112,use_cache=True,
                    pad_token_id=self.tk.pad_token_id)
            ans=self.tk.batch_decode(out[:,length:],skip_special_tokens=True)
            return [dict(hash=digest(z),tokens=l,answer=a) for z,l,a in zip(group,lens,ans)]

    def run(self,requests):
        todo={}
        for q in requests:
            key=digest(q)
            if self.dump and key not in self.used:
                with (self.out/(self.alias+'-prompts.jsonl')).open('a') as f:f.write(js((key,q))+'\n')
            self.used.add(key)
            if key not in self.db:todo[key]=q
        if todo:
            assert self.live,("missing response",next(iter(todo)))
            batch=16 if self.alias=='qwen' else 4
            qs=sorted(todo.values(),key=lambda z:len(z[1]))
            assert len(set(bool(q[-1]) for q in qs))==1
            start=time.monotonic()
            print('Requests',len(qs),'mode',bool(qs[0][-1]),flush=True)
            i=0
            while i<len(qs):
                try:
                    res=self.infer(qs[i:i+batch])
                except self.torch.OutOfMemoryError:
                    if batch==1:raise
                    batch=max(1,batch//2)
                    print('retry batch',batch,flush=True)
                    self.torch.cuda.empty_cache()
                    continue
                with self.path.open('a') as f:
                    for rec in res:
                        key=rec['hash']
                        assert key not in self.db
                        self.db[key]=rec
                        f.write(js(rec)+'\n')
                i+=len(res)
            print('elapsed',round(time.monotonic()-start,1),len(self.db),flush=True)
            self.save()
        result=[]
        for q in requests:
            val=self.db[digest(q)]
            if q[-1]:
                z=val['logits']
                assert len(z)==q[-1]
                result.append(z.index(max(z)))
            else:result.append(val['answer'])
        return result
