"""Follow up discrepancies from the first live run. Keep both receipts."""
from pathlib import Path
import sys,time
import replay,online
from runtime import HERE,b,snapshot,dbpath,read,closing,packet,observe,digest

def run(work,output):
    items=list(read(work/'bird/public.jsonl'))
    rows=list(read(HERE/'bird/decisions_Gemma31B.jsonl.gz'))
    proof=[]
    for name in ('bird_online','bird_Gemma31B'):
        for old in read(HERE/'replay'/(name+'.jsonl.gz')):
            if all(old.get(c,1) for c in ('agreement','prompt','cost','label','route','query')):continue
            i=old['id'];r=rows[i];item=items[i]
            assert r['db']==item['db']==old['db']
            events=[]
            base=b.actually_run
            def measured(cx,sql,allowed=None):
                t=time.monotonic()
                result=base(cx,sql,allowed)
                new=result[0]
                prev=r['observed'][sql]
                events.append(dict(sql_sha=digest(sql),first=prev['failure'],now=new['failure'],
                                   same=int(new['label']==prev['label']),ticks=new['ticks'],
                                   seconds=round(time.monotonic()-t,4)))
                return result
            b.actually_run=measured
            try:
                if name=='bird_online':
                    second=online.block((work,'bird',r['db'],[(item,r)]))[0]
                else:
                    with closing(snapshot(dbpath(work,'bird',r['db']))) as cx:
                        second=replay.replay_one(cx,item,r)
            finally:b.actually_run=base
            out=dict(test=name,observed=old,low_load=second,statements=events,
                     deadlines=sum(z['first']=='timeout' or z['now']=='timeout' for z in events))
            print(name,i,second,[(z['first'],z['now'],z['seconds']) for z in events],flush=True)
            proof.append(out)
    packet(output,proof)
if __name__=='__main__':run(Path(sys.argv[1]),Path(sys.argv[2]))
