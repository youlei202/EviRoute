"""Frozen phase5.1-v1 timing. Preflight is a separate, untimed process."""
import json
import os
import platform
import random
import subprocess
import sys
import time
from pathlib import Path
from time import perf_counter_ns

import duckdb
import sqlglot
from phase5_rq1_prepare import (
    CFG, DESIGN, LOCAL, LOCK, OUT as RQ1, ROOT, check, connect, digest,
    read, rows, task_from, write,
)
from t810_check import verify
from t810_plans import PLANS, execute, preaggregate
from t893b import attest

OUT = DESIGN.parent / "phase5_rq2"
SEEDS = (11, 23, 47)
ORDER = ("first", "second", "third", "fourth")
DEVICE = "ae3c6e7dd7488e2f38f802997ee6be5a2c5c0f96f6cba5d1077144c0e794e553"


def sha(path):
    return digest(path.read_bytes())


def canonical(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"))


def env():
    return dict(
        pid=os.getpid(), start_ns=time.time_ns(), command=sys.argv,
        machine=platform.machine(), system=platform.platform(), python=sys.version,
        cpu=subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip(),
        memory=int(subprocess.check_output(["sysctl", "-n", "hw.memsize"])),
        logical_cpu=os.cpu_count(), load=os.getloadavg(),
        power=subprocess.check_output(["pmset", "-g", "batt"],text=True).strip(),
        database=duckdb.__version__, sqlglot=sqlglot.__version__, config=CFG,
        clock=vars(time.get_clock_info("perf_counter")), registry=LOCK,
        runner=sha(Path(__file__)), timing=sha(DESIGN/"timing.csv"),
    )


def setup():
    check()
    assert sha(RQ1/"SHA256SUMS")==DEVICE
    prior = {name:sig for sig,name in (r.split("  ",1) for r in
             (RQ1/"SHA256SUMS").read_text().splitlines())}
    for p in [RQ1/n for n in ["prompts.json","snapshots.json","reference.json"]]+[
            ROOT/"studies/phase5_rq1_prepare.py"]:
        assert prior[str(p.relative_to(ROOT))]==sha(p)
    reg = read(DESIGN/"protocol.json")
    assert tuple(reg["seeds"]) == SEEDS and tuple(reg["rq2"]["plans"]) == PLANS
    schedule = rows("timing.csv")
    assert len(schedule)==len({r["block"] for r in schedule})==1173
    inputs = rows("inputs.csv")
    assert len(inputs)==len({r["state"] for r in inputs})==23
    iterator = iter(schedule)
    for seed in SEEDS:
        rng = random.Random(seed)
        for item in inputs:
            for i in range(17):
                block=next(iterator)
                order=list(PLANS)
                rng.shuffle(order)
                assert (int(block["process_seed"]),block["panel"],block["state"]) == (
                    seed,item["panel"],item["state"])
                assert (block["phase"],int(block["round"])) == (
                    ("warmup",i+1) if i<2 else ("measured",i-1))
                assert [block[k] for k in ORDER]==order
    return inputs,schedule


def snapshot(item):
    s, k = item["state"],item["request"]
    meta = read(RQ1/"snapshots.json")[s]
    path = LOCAL/(s+".duckdb")
    assert meta["requests"]==[k] and meta["sha256"]==sha(path)
    task,tables = task_from(read(RQ1/"prompts.json")[k])
    assert digest(task.text.encode()) == item["sql_sha256"]
    assert task.roster==item["upstream"] and "+".join(task.keys)==item["key"]
    db=connect(path)
    assert db.execute("SELECT current_setting('threads')").fetchone()==(1,)
    assert sorted(r[0] for r in db.execute("SHOW TABLES").fetchall())==tables
    return db,task,meta["sha256"]


def preflight(inputs):
    OUT.mkdir(exist_ok=False)
    write(OUT/"environment.json",env())
    prior=read(DESIGN.parent/"t810/checks.json")["states"]
    refs=read(RQ1/"reference.json")["states"]
    checks={}
    for item in inputs:
        s=item["state"]
        db,task,sig=snapshot(item)
        with db:
            n=attest(db,task.roster,task.keys)
            # Frozen verifier replays all versions, then checks 3 keyed plans
            # and each of the 4 full receipts before returning.
            verified=verify(db,task,n)
            assert all(v==prior[s][k] for k,v in verified.items()),s
            a=task.compile()
            assert [verified["receipt"][k]["after"] for k in a.labels]==refs[item["request"]][s]["after"]
            explains={}
            for plan in PLANS:
                sql=preaggregate(a) if plan=="preagg" else a.query(plan,n)
                assert digest(sql.encode())==verified["sql_sha256"][plan]
                plan_tree=dict(db.execute("EXPLAIN (FORMAT JSON) "+sql).fetchall())
                explains[plan]=dict(sql=sql, physical=json.loads(plan_tree["physical_plan"]))
            write(OUT/(s+".plans.json"),explains)
            checks[s]=dict(verified, snapshot=sig, keyed_equal={
                p:verified["counts_verified"] for p in ("preagg","row","group")},
                receipt_sha256=digest(canonical(verified["receipt"]).encode()),
                explain_sha256=sha(OUT/(s+".plans.json")))
            print("verified",s,n,flush=True)
    write(OUT/"verified.json",checks)
    write(OUT/"lock.json",{p.name:sha(p) for p in (OUT/"environment.json",OUT/"verified.json")})


def measure(db,task,n,plan,ref):
    try:
        start=perf_counter_ns()
        receipt=execute(db,task,plan,n)
        encoded=json.dumps(receipt,sort_keys=True,separators=(",",":"))
        elapsed=perf_counter_ns()-start
        signature=digest(encoded.encode())
        good=(receipt==ref["receipt"] and signature==ref["receipt_sha256"] and elapsed>0)
        record=dict(plan=plan,elapsed_ns=elapsed,receipt_sha256=signature,ok=good)
        if not good:
            record["returned"]=receipt
        return record
    except Exception as exc:
        return dict(plan=plan,ok=False,error=repr(exc))


def run(seed,inputs,schedule):
    assert seed in SEEDS
    for name,sig in read(OUT/"lock.json").items():
        assert sha(OUT/name)==sig
    current=env()
    original=read(OUT/"environment.json")
    for f in ("runner","registry","timing","cpu","system","database","sqlglot","python","config"):
        assert current[f]==original[f]
    for earlier in SEEDS[:SEEDS.index(seed)]:
        assert read(OUT/f"end-{earlier}.json")["end_ns"]<=current["start_ns"]
    write(OUT/f"host-{seed}.json",current)
    checks=read(OUT/"verified.json")
    with (OUT/f"run-{seed}.jsonl").open("x") as out:
        for item in inputs:
            state=item["state"]
            ref=checks[state]
            db,task,signature=snapshot(item)
            assert signature==ref["snapshot"]
            with db:
                start=perf_counter_ns()
                n=attest(db,task.roster,task.keys)
                cert=perf_counter_ns()-start
                assert n==ref["rows"] and cert>0
                row=dict(state=state,seed=seed,n=n,cert_ns=cert,blocks=[])
                for b in schedule:
                    if int(b["process_seed"])!=seed or b["state"]!=state:
                        continue
                    events=[measure(db,task,n,b[k],ref) for k in ORDER]
                    row["blocks"].append(dict(id=b["block"],events=events))
                assert len(row["blocks"])==17
                print(canonical(row),file=out,flush=True)
    write(OUT/f"end-{seed}.json",dict(end_ns=time.time_ns(),load=os.getloadavg(),
                                     log=sha(OUT/f"run-{seed}.jsonl")))


if __name__=="__main__":
    cases,blocks=setup()
    if sys.argv[1]=="prepare":
        preflight(cases)
    else:
        run(int(sys.argv[1]),cases,blocks)
