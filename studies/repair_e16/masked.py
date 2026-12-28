"""Refit the exploratory M-I ranking on discovery labels, using the E15 forest."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from studies.repair_e15 import evaluate as ev, rank
from theory import transfer as tr


def tasks(features):
    """The reserved rows supply predictors only. No reserved labels are opened."""
    for model in tr.MODELS:
        for panel in tr.PANELS:
            train = []
            for row in tr.load(panel, model):
                if "pair" not in row:
                    continue
                actions = row["pair"]["answers"]
                y = row["reference"]
                delta = int(actions["M"][0] == y) - int(actions["I"][0] == y)
                key = (panel, model, row["db"], row["id"])
                train.append((features[key], delta))
            dbs = {x[2] for x, _ in train}
            for held in sorted(dbs):
                yield (
                    [(x, y) for x, y in train if x[2] != held],
                    [x for x, y in train if x[2] == held],
                )
            if panel == "bird":
                target = [x for x in features.values() if x[0] == "reserved" and x[1] == model]
                assert dbs.isdisjoint(x[2] for x in target)
                yield train, target


def fit(output, workers):
    tr.check_inputs()
    features = {tuple(x[:4]): x for x in ev.records(ev.DATA / "features.jsonl.gz")}
    with ProcessPoolExecutor(workers) as pool:
        pred = sorted(row for block in pool.map(rank.fit, tasks(features)) for row in block)
    assert len(pred) == len(features) == 6645
    assert {row[:4] for row in pred} == set(features)
    if output.exists():
        raise FileExistsError(output)
    rank.dump(output, pred)
    print(f"Fitted {len(pred):,} out-of-database M-I scores.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New .jsonl.gz file")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    fit(args.output, args.workers)
