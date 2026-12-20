"""Rebuild only the two schedules from the original registration, without answers or inference."""
import csv
import io
import json
import random
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "phase5_design"
PLANS = ["replay", "preagg", "row", "shared_cte", "shared_outer"]


def rows(name):
    with (SOURCE / name).open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def schedules():
    original = [r for r in rows("rq1.csv") if r["method"] == "row"]
    inputs = rows("inputs.csv")
    requests = json.loads((SOURCE / "requests.json").read_bytes())
    worlds = [w["world"] for w in rows("worlds.csv")]
    assert len(set(worlds)) == len(worlds) == 256
    assert len({r["state"] for r in inputs}) == len(inputs) == 23
    assert len(original) == len(requests) == 15
    assert {r["request"] for r in original} == set(requests)
    jobs = []
    for r in original:
        key, panel = r["request"], r["panel"]
        assert panel == requests[key]["panel"]
        states = [x["state"] for x in inputs if x["request"] == key]
        if panel == "mechanism":
            assert not states
            states = worlds
        assert states
        jobs.append(dict(slot="rqs1-"+key, request=key, panel=panel, method="mutation_replay",
                         bindings=len(states), states="|".join(states)))
    assert Counter(j["panel"] for j in jobs) == dict(main=9, sensitivity=2, mechanism=4)
    assert sum(j["bindings"] for j in jobs) == 1047
    timing = []
    for seed in (11, 23, 47):
        rng = random.Random(seed)
        for row in inputs:
            for i in range(17):
                order = PLANS.copy()
                rng.shuffle(order)
                timing.append(dict(block=f"rqs1-{seed}-{row['state']}-{i:02d}",
                                   process_seed=seed, panel=row["panel"], state=row["state"],
                                   phase="warmup" if i < 2 else "measured",
                                   round=i+1 if i < 2 else i-1,
                                   **dict(zip(("first","second","third","fourth","fifth"),order,strict=True))))
    assert len(timing) == len({r["block"] for r in timing}) == 1173
    assert Counter((r["panel"],r["phase"]) for r in timing) == {
        ("main","warmup"):54, ("main","measured"):405,
        ("sensitivity","warmup"):84, ("sensitivity","measured"):630}
    return {"rq1.csv": jobs, "timing.csv": timing}


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--create"]):
        raise SystemExit("Use python3 register.py [--create] with assertions enabled.")
    for name, tasks in schedules().items():
        buf = io.StringIO()
        out = csv.DictWriter(buf, fieldnames=list(tasks[0]), lineterminator="\n")
        out.writeheader()
        out.writerows(tasks)
        content = buf.getvalue().encode()
        if sys.argv[1:]:
            with (HERE/name).open("xb") as f:
                f.write(content)
        assert (HERE/name).read_bytes() == content, name
        print(name, len(tasks), "verified")
