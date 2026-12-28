"""Compare regenerated prompt lists and plans in an isolated second run."""

from hashlib import sha256
from pathlib import Path
import csv
import gzip
import json
import sys


def digest(path):
    with path.open("rb") as f:
        return sha256(f.read()).hexdigest()


def read(path):
    with gzip.open(path, "rt") as f:
        yield from map(json.loads, f)


def compare(original, replay, stage, model):
    stem = f"{stage}_{model}"
    file = stem + ".jsonl"
    h = digest(replay / file)
    assert h == digest(original / file)
    name = stem + ".map.gz"
    n = 0
    timed = set()
    changed = set()
    selected = set()
    for a, b in zip(read(original / name), read(replay / name), strict=True):
        n += 1
        for row in a, b:
            for cap in row.get("caps", {}).values():
                for v in cap["logs"].values():
                    v.pop("us", None)
        x, y = (row.pop("observed", {}) for row in (a, b))
        assert x.keys() == y.keys()
        for q in x:
            for z in x, y:
                z[q].pop("ticks", None)
            if x[q] == y[q]:
                continue
            if "pair" in a:
                selected.add(a["id"])
            if "timeout" in (x[q]["failure"], y[q]["failure"]):
                timed.add(a["id"])
            else:
                assert "'now'" in q and x[q]["rows"] == y[q]["rows"]
                changed.add(a["id"])
        assert a == b, (stem, a["id"])
    return [stage, model, n, h, len(timed), len(changed), len(selected)]


if __name__ == "__main__":
    original, replay, output = map(Path, sys.argv[1:])
    rows = [
        compare(original, replay, stage, m)
        for m in ("32B", "Gemma31B")
        for stage in ("holdreview", "spidersweep", "birdsweep", "holdchecks")
    ]
    with output.open("w") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "stage",
                "model",
                "records",
                "input_sha",
                "timeout_changes",
                "clock_changes",
                "eligible_with_changed_drafts",
            ]
        )
        writer.writerows(rows)
