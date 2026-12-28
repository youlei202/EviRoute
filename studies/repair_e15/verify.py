"""Verify the frozen replication, compressed tables and preregistered checks."""

import argparse
import csv
import hashlib
import json
import tempfile
from pathlib import Path
from collections import Counter

import evaluate
import reference

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DATA = HERE / "data"


def check(path, expected):
    with path.open("rb") as src:
        assert hashlib.file_digest(src, "sha256").hexdigest() == expected, path


def checks():
    for name in ("protocol", "rank", "release"):
        for line in (HERE / (name + ".sha256")).read_text().splitlines():
            sha, path = line.split("  ")
            check(ROOT / path, sha)
    blind = json.loads((DATA / "pre_score.json").read_text())
    for name in ("PLAN.md", "protocol.sha256", "rank.sha256"):
        check(HERE / name, blind[name])
    for name in ("forest.jsonl.gz", "features.jsonl.gz"):
        check(DATA / name, blind[name])
    check(DATA / "reserved_manifest.json", blind["manifest.json"])
    reserve = json.loads((DATA / "reserved_manifest.json").read_text())
    original = json.loads((HERE.parent / "repair_e13/bird/manifest.json").read_text())
    assert len(set(reserve["source_ids"])) == reserve["n"] == 1829
    assert set(reserve["source_ids"]).isdisjoint(original["source_ids"])
    assert {k: v["n"] for k, v in reserve["databases"].items()} == original["reserved"]
    assert len(reserve["databases"]) == 14
    prior = {
        d["db_sha"]
        for k in ("bird", "spider")
        for d in json.loads((HERE.parent / f"repair_e13/{k}/manifest.json").read_text())[
            "databases"
        ].values()
    }
    assert prior.isdisjoint(d["db_sha"] for d in reserve["databases"].values())
    for model in evaluate.tr.MODELS:
        rr = list(evaluate.records(DATA / f"reserved_{model}.jsonl.gz"))
        assert [x["id"] for x in rr] == list(range(1829))
        assert Counter(s["db"] for s in rr) == original["reserved"]
        assert all(not x.get("failed") for x in rr)
    with (DATA / "collation.csv").open() as f:
        c = list(csv.DictReader(f))
    assert len(c) == 55 and len({r["group"] for r in c}) == 20
    assert len({r["group"] for r in c if int(r["nocase_rows"])}) == 3
    assert sum(int(r["original_loss"]) for r in c) == 4
    assert all(int(r["nocase_rows"]) for r in c if int(r["original_loss"]))
    with (DATA / "lookups.csv").open() as f:
        rows = list(csv.DictReader(f))
        assert sum(not s["replay_failure"] for s in rows) == 156
    with (DATA / "replay.csv").open() as f:
        replay = {(r["stage"], r["model"]): r for r in csv.DictReader(f)}
    assert len(replay) == 8
    assert sum(int(r["clock_changes"]) for r in replay.values()) == 2
    assert sum(int(r["timeout_changes"]) for r in replay.values()) == 2
    for m in evaluate.tr.MODELS:
        for phase in ("holddraft", "holdreview", "spidersweep", "birdsweep", "holdchecks"):
            receipts = [
                (name, s)
                for name, s in json.loads((DATA / "gpu.json").read_text()).items()
                if name.startswith(phase + "_" + m + "_")
            ]
            assert len(receipts) == (4 if m == "Gemma31B" else 1)
            assert len({v["input_sha"] for _, v in receipts}) == 1
            assert {v["shard"] for _, v in receipts} == set(range(len(receipts)))
            assert all(v["count"] > 0 and v["vllm"] == "0.26.0" for _, v in receipts)
            if phase == "holddraft":
                assert sum(v["count"] for _, v in receipts) == 1829
            else:
                assert replay[phase, m]["input_sha"] == receipts[0][1]["input_sha"]
            for name, log in receipts:
                assert log["seed"] == 11 and log["temperature"] == 0 and log["gpu"] == "NVIDIA B200"
                assert log["model"] == m and log["shards"] == len(receipts)
                code = "qwen_infer.py" if m == "32B" else "infer.py"
                check(HERE.parent / "repair_e13" / code, log["code_sha"])
                check(HERE.parent / "repair_e11c/prompt.py", log["prompt_sha"])
                if phase in ("holddraft", "holdreview"):
                    assert log["output_sha"] == blind[name + "l"]
                    assert (
                        hashlib.sha256(
                            (json.dumps(log, indent=2, sort_keys=True) + "\n").encode()
                        ).hexdigest()
                        == blind[name]
                    )
                    if phase == "holddraft":
                        assert log["input_sha"] == reserve["draft"]


def main():
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    checks()
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        evaluate.run(folder)
        reference.run(folder)
        results = HERE / "results"
        assert {k.name for k in results.glob("*.csv")} == {k.name for k in folder.glob("*.csv")}
        for r in sorted(folder.glob("*.csv")):
            assert r.read_bytes() == (results / r.name).read_bytes(), r.name
        if args.output:
            args.output.mkdir(parents=True, exist_ok=False)
            for r in folder.glob("*.csv"):
                (args.output / r.name).write_bytes(r.read_bytes())
    print(
        "Verified the 14-database replication, allocation baselines, risk, timings, collation, field caps and reference checks."
    )


if __name__ == "__main__":
    main()
