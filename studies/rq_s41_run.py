"""S4.1 six-plan supplement derived from the archived S4 runner. Separate, read-only preflight and three sequential processes."""
import csv
import json
import os
import sys
import time
from pathlib import Path
from time import perf_counter_ns

import phase5_rq2_run as old
from phase5_rq1_prepare import ROOT, digest, read, write
from rq_s1_replay import PLAN, LOCK, verify_files, sha
from rq_s2_check import OUT as S2, physical, provenance
from rq_s2_plans import ADDED, PLANS as FIVE, execute as shared_execute, query
from t810_plans import preaggregate, execute as original_execute
from t81 import quoted
from t893b import attest

BASE = PLAN.parent / "rq_supplement_v1_s41"
REG = BASE / "registration"
OUT = BASE / "timing"
PLANS = (*FIVE, "group")
ORDER = (*old.ORDER, "fifth", "sixth")
SEEDS = old.SEEDS


def setup():
    inputs, _ = old.setup()
    assert os.environ["PYTHONHASHSEED"] == "0"
    assert sha(PLAN/"SHA256SUMS") == LOCK
    verify_files(PLAN/"SHA256SUMS")
    assert provenance() == read(S2/"environment.json")
    assert sha(Path(old.__file__)) == read(old.OUT/"environment.json")["runner"]
    verify_files(REG/"SHA256SUMS")
    with (REG/"timing.csv").open() as f:
        schedule = list(csv.DictReader(f))
    assert len(schedule) == len({b["block"] for b in schedule}) == 1173
    assert all(sorted(b[k] for k in ORDER) == sorted(PLANS) for b in schedule)
    info = old.env()
    info.update(runner=sha(Path(__file__)), harness=sha(Path(old.__file__)),
                timing=sha(REG/"timing.csv"), supplement=sha(REG/"SHA256SUMS"), provenance=provenance(),
                plans=list(PLANS), hashseed=os.environ["PYTHONHASHSEED"])
    return inputs, schedule, info


def prepare(inputs, info):
    for directory in (old.OUT, S2, PLAN.parent/"t810"):
        verify_files(directory/"SHA256SUMS")
    verify_files(PLAN.parent/"rq_supplement_v1_s4/SHA256SUMS")
    OUT.mkdir(exist_ok=False)
    write(OUT/"environment.json", info)
    refs = read(old.OUT/"verified.json")
    s2 = {}
    with (S2/"checks.jsonl").open() as f:
        for line in f:
            x = json.loads(line)
            if x["state"] in refs:
                assert x["state"] not in s2
                s2[x["state"]] = x
    assert len(s2) == len(refs) == len(inputs) == 23
    checked = {}
    for item in inputs:
        state = item["state"]
        ref, pair = refs[state], s2[state]
        db, task, sig = old.snapshot(item)
        assert sig == ref["snapshot"] and pair["request"] == item["request"]
        assert ref["receipt"] == pair["oracle"]
        assert digest(old.canonical(pair["oracle"]).encode()) == ref["receipt_sha256"]
        n = ref["rows"]
        assert n == pair["n"]
        plans = {}
        with db:
            audit = task.compile()
            assert ref["keyed_equal"]["group"] == n * len(audit.labels)
            fields = ", ".join(quoted(k) for k in audit.probes)
            summary = (f"SELECT count(*), sum(copies) FROM (SELECT {fields}, count(*) AS copies "
                       f"FROM {quoted(audit.source)} GROUP BY ALL) groups_")
            groups, members = db.execute(summary).fetchone()
            assert members == n and 0 < groups <= n
            for plan in PLANS:
                if plan in ADDED:
                    test = pair["reports"][plan]
                    assert test["ok"] and test["keys"]["ok"] and test["receipt"] == pair["oracle"]
                    sql = query(audit, plan, n)
                    expected = test["sql_sha256"]
                else:
                    sql = preaggregate(audit) if plan == "preagg" else audit.query(plan, n)
                    expected = ref["sql_sha256"][plan]
                assert digest(sql.encode()) == expected, (state, plan)
                plans[plan] = dict(sql=sql, physical=physical(db, sql))
        path = OUT / f"{state}.plans.json"
        write(path, plans)
        checked[state] = dict(snapshot=sig, rows=n, groups=groups, probes=list(audit.probes), explain_sha256=sha(path),
                              receipt=pair["oracle"], receipt_sha256=ref["receipt_sha256"])
    write(OUT/"verified.json", checked)
    write(OUT/"lock.json", {p.name:sha(p) for p in OUT.glob("*.json")})
    print("Preflight sealed", len(checked), "states, runner", info["runner"], flush=True)


def measure(db, task, plan, n, ref):
    try:
        execute = shared_execute if plan in ADDED else original_execute
        start = perf_counter_ns()
        receipt = execute(db, task, plan, n)
        encoded = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
        elapsed = perf_counter_ns()-start
        signature = digest(encoded.encode())
        good = elapsed > 0 and receipt == ref["receipt"] and signature == ref["receipt_sha256"]
        event = dict(plan=plan, elapsed_ns=elapsed, ok=good, receipt_sha256=signature)
        if not good:
            event["returned"] = receipt
        return event
    except Exception as exc:
        return dict(plan=plan, ok=False, error=repr(exc))


def run(seed, inputs, schedule, info):
    assert seed in SEEDS
    for file, sig in read(OUT/"lock.json").items():
        assert sha(OUT/file) == sig
    preflight = read(OUT/"environment.json")
    for key in preflight.keys()-{"pid","start_ns","command","load","power"}:
        assert info[key] == preflight[key], key
    for prior in SEEDS[:SEEDS.index(seed)]:
        assert read(OUT/f"end-{prior}.json")["end_ns"] <= info["start_ns"]
    write(OUT/f"host-{seed}.json", info)
    refs = read(OUT/"verified.json")
    path = OUT/f"run-{seed}.jsonl"
    with path.open("x") as f:
        for item in inputs:
            state = item["state"]
            ref = refs[state]
            db, task, sig = old.snapshot(item)
            assert sig == ref["snapshot"]
            with db:
                start = perf_counter_ns()
                n = attest(db, task.roster, task.keys)
                cert = perf_counter_ns()-start
                assert n == ref["rows"] and cert > 0
                blocks = []
                for b in schedule:
                    if int(b["process_seed"]) != seed or b["state"] != state:
                        continue
                    events = [measure(db,task,b[k],n,ref) for k in ORDER]
                    blocks.append(dict(id=b["block"], events=events))
                assert len(blocks) == 17
                print(old.canonical(dict(state=state, seed=seed, n=n, cert_ns=cert,
                                         blocks=blocks)), file=f, flush=True)
    write(OUT/f"end-{seed}.json", dict(end_ns=time.time_ns(), load=os.getloadavg(), log=sha(path)))


if __name__ == "__main__":
    cases, orders, host = setup()
    if sys.argv[1:] == ["prepare"]:
        prepare(cases, host)
    else:
        run(int(sys.argv[1]), cases, orders, host)
