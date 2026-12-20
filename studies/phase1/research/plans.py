"""Replay the exploratory design in decision-plan.md. Python 3.12.12 + SQLite 3.46.1."""
import collections
import hashlib
import itertools
import json
import random
import sqlite3
import statistics
from cases import ROOT,PREVIEW,VERIFY,AUDIT,execute,database,receipt,batches,FIELDS
from audit import outcome,scope

def jdump(x): return json.dumps(x,ensure_ascii=False,sort_keys=True)
def hashkey(c): return hashlib.sha256(c["case_id"].encode()).hexdigest()
def idloc(loc):return loc.get("provider",loc["slot"])
def paid_preview_rank(tag,response):
    freq=collections.Counter(o["observed"] for o in response)
    def score(o):
        return freq[o["observed"]] if tag=="flights" else int(o["observed"]!="")
    return [item["slot"] for item in sorted(response,key=score)]

def plans(c,priors):
    locations=c["locations"]
    blind=sorted(locations,key=lambda item:-priors[idloc(item)])
    return [item["slot"] for item in blind]

# One SQL statement per plan. No reference value for a candidate is available to the policy.
SQL={
    "full_join":AUDIT+" WHERE d.val<>r.val",
    "early_join":AUDIT+" WHERE d.val<>r.val LIMIT 1",
    "all_pairs":AUDIT,
    "one_rare":AUDIT+" WHERE d.slot=(SELECT min(slot) FROM d GROUP BY val ORDER BY count(*),min(slot) LIMIT 1)",
    "first_index":AUDIT+" WHERE d.slot=(SELECT slot FROM d ORDER BY val,slot LIMIT 1)",
    "last_index":AUDIT+" WHERE d.slot=(SELECT slot FROM d ORDER BY val DESC,slot DESC LIMIT 1)",
    "index_outlier":AUDIT+""" WHERE d.slot=coalesce(
        (SELECT slot FROM d WHERE val<(SELECT val FROM d ORDER BY val LIMIT 1 OFFSET 1) LIMIT 1),
        (SELECT slot FROM d ORDER BY val DESC LIMIT 1))""",
    "rayyan_index":AUDIT+" WHERE d.val='' LIMIT 1",
    "flights_format":AUDIT+""" WHERE d.val NOT GLOB '[0-9]:[0-5][0-9] [ap].m.'
        AND d.val NOT GLOB '[0-9][0-9]:[0-5][0-9] [ap].m.' LIMIT 1""",
}

def policy_set(tag):
    return ["dev_order","first","preview","delay","delegate","delegate_plus_1","full_join","early_join",
            "all_pairs","batch_dev","one_rare","first_index","last_index","index_outlier",
            "rayyan_index" if tag=="rayyan" else "flights_format"]

def replay(c,policy,priors,rows,B):
    cid=c["case_id"]
    db=database(rows)
    b=B
    pc,vc=c["preview_cost"],c["verify_cost"]
    order=plans(c,priors)
    purchased,events=[],[]
    aborted=0
    edge=0
    fullcost=None
    def point(s):
        nonlocal b
        assert b>=vc
        out,cost=execute(db,VERIFY,(s,))
        assert cost==vc
        b-=cost
        rr=receipt(out[0])
        events.append(dict(action="verify",slot=s,cost=cost))
        purchased.append(rr)
        return rr
    if policy in ("dev_order","first","preview","delay","delegate","delegate_plus_1"):
        if policy=="first":order=sorted(order)
        plan=order[:b//vc]
        if policy in ("preview","delay","delegate","delegate_plus_1"):
            if policy=="delegate_plus_1" and b>=1:
                b-=1
                events.append(dict(action="service_fee",cost=1))
            plan=[]
            if b>=pc:
                out,cost=execute(db,PREVIEW)
                assert cost==pc
                b-=cost
                events.append(dict(action="preview",cost=cost))
                if policy!="delay":
                    order=paid_preview_rank(c["dataset"],[dict(slot=s,observed=x) for s,x in out])
                plan=order[:b//vc]
        # All slots in this plan are committed as a block before the first verification.
        for s in plan:point(s)
    else:
        params=[]
        if policy=="batch_dev":
            params=order[:b//vc]
            sql=AUDIT+" WHERE d.slot IN ("+",".join("?" for _ in params)+")"
        else:sql=SQL[policy]
        out,cost=execute(db,sql,params,cap=b)
        if out is None:
            aborted=1
            assert cost==b
        else:purchased.extend(receipt(row) for row in out)
        # Separate offline profiling: unbounded run is excluded from all receipts and decisions.
        raw,fullcost=execute(db,sql,params)
        if fullcost==b:edge=int(out is None)
        assert out is None or raw==out
        events.append(dict(action=policy,cost=cost,params=params,aborted=aborted))
        b-=cost
    assert b>=0
    db.close()
    f,y=outcome(cid,purchased)
    return dict(case_id=cid,dataset=c["dataset"],policy=policy,budget=B,spent=B-b,F=f,
                receipts=purchased,events=events,interrupted=aborted,at_boundary=edge,uncapped_cost=fullcost)

def bootstrap(delta):
    rng=random.Random(40246)
    n=len(delta)
    med=[sum(rng.choices(delta,k=n))/n for _ in range(5000)]
    med.sort()
    return [round(100*med[i],2) for i in [125,4874]]

def paired(obs,left,right):
    delta=[a["F"]-b["F"] for a,b in zip(obs[left],obs[right])]
    assert all(a["case_id"]==b["case_id"] for a,b in zip(obs[left],obs[right]))
    return dict(left=left,right=right,wins=delta.count(1),losses=delta.count(-1),
                pp=round(100*sum(delta)/len(delta),2),descriptive_iid_bootstrap=bootstrap(delta))

def summary(log):
    return dict(F=sum(z["F"] for z in log),n=len(log),
        spent=round(statistics.mean(z["spent"] for z in log),2),
        timeouts=sum(z["interrupted"] for z in log),boundary=sum(z["at_boundary"] for z in log),
        uncapped_minmax=[min(z["uncapped_cost"] for z in log),max(z["uncapped_cost"] for z in log)] if
        log[0]["uncapped_cost"] is not None else None)

def after_the_fact(instances):
    """Hindsight shared priority over only locations needing a repair. No per-case oracle."""
    endpoints=[]
    for c in instances:
        s,= [z["slot"] for z in c["verify"] if z["observed"]!=z["expected"]]
        endpoints.append(idloc(c["locations"][s-1]))
    keys=sorted(set(endpoints))
    if instances[0]["dataset"]=="rayyan":
        k=instances[0]["budget"]//19
        best=[p for p,v in collections.Counter(endpoints).most_common(k)]
        return dict(n=len(instances),F=sum(p in best for p in endpoints),order=best)
    def value(permutation):
        n=0
        for c,key in zip(instances,endpoints):
            here=[p for p in permutation if any(z["provider"]==p for z in c["locations"])]
            n+=int(key in here[:c["budget"]//19])
        return n
    score,order=max((value(order),order) for order in itertools.permutations(keys))
    return dict(n=len(instances),F=score,order=order)

def main():
    data=[json.loads(line) for line in (ROOT/"cases.jsonl").read_text().splitlines()]
    result={}
    with (ROOT/"query-ledger.jsonl").open("w") as log:
        for tag in FIELDS:
            ds=sorted([c for c in data if c["dataset"]==tag],key=hashkey)
            dev=ds[:len(ds)//3]
            test=ds[len(dev):]
            priors=collections.Counter()
            for c in dev:
                s,=[z["slot"] for z in c["verify"] if z["observed"]!=z["expected"]]
                priors[idloc(c["locations"][s-1])]+=1
            observed=collections.defaultdict(lambda: collections.defaultdict(list))
            allrows=batches(tag)
            counts=collections.Counter(sum(row[2]!=row[3] for row in rows) for rows in allrows.values())
            for c in ds:
                cid=c["case_id"]
                rows=allrows[cid.split("/",1)[1]]
                assert len(scope(cid))==len(rows)
                prices={"one":19,"two":38,"main":c["budget"],"extra":c["budget"]+19,"full":len(rows)*19}
                for key,B in prices.items():
                    for pol in policy_set(tag):
                        rr=replay(c,pol,priors,rows,B)
                        rr.update(band=key,split="comparison" if c in test else "development")
                        observed[key][pol].append(rr)
                        print(jdump(rr),file=log)
            res=dict(input_groups=len(allrows),mismatches=counts,frequency=priors,
                dev=[c["case_id"] for c in dev],test=[c["case_id"] for c in test])
            for group,subset,cut in [("all",ds,0),("comparison",test,len(dev))]:
                stats={}
                for band,meta in observed.items():
                    stats[band]={p:summary(logs[cut:]) for p,logs in meta.items()}
                stats["hindsight"]=after_the_fact(subset)
                stats["expected_random_direct"]=round(sum((c["budget"]//19)/len(c["locations"]) for c in subset),3)
                cc={k:v[cut:] for k,v in observed["main"].items()}
                stats["pairs"]=[paired(cc,"preview",p) for p in ["delay","dev_order","delegate",
                    "rayyan_index" if tag=="rayyan" else "index_outlier"]]
                res[group]=stats
            result[tag]=res
    result["sqlite_version"]=sqlite3.sqlite_version
    result["plans"]=SQL
    (ROOT/"plans.json").write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")

if __name__=="__main__":main()
