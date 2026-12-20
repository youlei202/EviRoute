"""Independent replay of model outcomes on raw paid receipts, plus matched external controls."""
from collections import Counter,defaultdict
import hashlib,json
from cases import ROOT,PREVIEW,VERIFY,execute,receipt,database,batches,FIELDS
from audit import outcome

def read(path):
    return [json.loads(row) for row in path.read_text().splitlines() if row]

def decode(text):
    text=text.strip()
    if text.startswith("```") and text.endswith("```"):text=text.split("\n",1)[1][:-3]
    def safe(xs):
        val=dict(xs)
        if len(val)!=len(xs):raise ValueError
        return val
    try:
        answer=json.loads(text,object_pairs_hook=safe)
        if isinstance(answer,dict) and answer.get("status")!="unresolved":return answer
    except (ValueError,TypeError):
        return None

def main():
    loc=ROOT.parent/"behavior"
    data={c["case_id"]:c for c in read(ROOT/"cases.jsonl")}
    inputs={t:batches(t) for t in FIELDS}
    partition=json.loads((ROOT/"plans.json").read_text())
    cross=read(ROOT/"crosscheck-ledger.jsonl")
    ext={r["case_id"]:r for r in cross if r["dataset"] not in FIELDS}
    def key(cid):return hashlib.sha256(cid.encode()).hexdigest()
    candidate={}
    for cid in sorted(ext,key=key):
        candidate.setdefault(cid.rsplit("#column",1)[0],cid)
    ids=sorted(candidate.values(),key=key)[:100]
    assert len(set(ids))==100
    def metrics(subset):
        names=ext[ids[0]]["methods"]
        summary={k:sum(ext[cid]["methods"][k]["F"] for cid in subset) for k in names}
        summary["n"]=len(subset)
        summary["source_prefix"]=len(set(ext[cid]["source_group"] for cid in subset))
        summary["pair_counts"]={}
        for alt in ["delay","first","early_join","edges"]:
            diffs=[ext[cid]["methods"]["rare"]["F"]-ext[cid]["methods"][alt]["F"] for cid in subset]
            summary["pair_counts"]["rare_v_"+alt]={"wins":diffs.count(1),"losses":diffs.count(-1)}
        return summary
    dedup={}
    for cid in sorted(ext,key=key):dedup.setdefault(ext[cid]["block_sha"],cid)
    result=dict(external_all=metrics(list(ext)),external_matched=metrics(ids),
                external_distinct_observed=metrics(list(dedup.values())))
    for alias in ("qwen","phi"):
        answers={z["hash"]:z for z in read(loc/"output"/(alias+"-answers.jsonl"))}
        raw=read(loc/"output"/(alias+"-public.jsonl"))
        external=read(loc/"external"/(alias+"-trials.jsonl"))
        assert len(raw)==420 and len(external)==600
        assert set(z["case"] for z in external)==set(ids)
        stats=defaultdict(Counter)
        for z in raw:
            tag,g=z["case"].split("/",1)
            rec=data[z["case"]]
            db=database(inputs[tag][g])
            paid=0
            items=[]
            for a in z["steps"]:
                if a=="STOP":continue
                if a=="PREVIEW":
                    out,c=execute(db,PREVIEW)
                    assert [dict(slot=s,observed=x) for s,x in out]==rec["preview"]
                else:
                    s=int(a.split()[-1])
                    out,c=execute(db,VERIFY,(s,))
                    items.append(receipt(out[0]))
                    assert items[-1]==rec["verify"][s-1]
                paid+=c
            db.close()
            assert paid==z["paid"]<=z["budget"]==rec["budget"]
            f,y=outcome(z["case"],items,decode(answers[z["report_key"]]["answer"]))
            assert (f,y)==(z["F"],z["Y"])
            if z["case"] in partition[tag]["test"]:
                stats[tag+"/"+z["arm"]].update(F=f,Y=y,n=1,paid=paid)
        for z in external:
            slots=[int(a.split()[1]) for a in z["steps"] if a.startswith("VERIFY")]
            assert 19*len(slots)+47*int("PREVIEW" in z["steps"])==z["paid"]<=z["budget"]==66
            assert int(ext[z["case"]]["target_slot"] in slots)==z["F"]
            stats["external/"+z["arm"]].update(F=z["F"],n=1,paid=z["paid"])
        result[alias]=stats
    (ROOT/"audit_results.json").write_text(json.dumps(result,indent=2)+"\n")

if __name__=="__main__":main()
