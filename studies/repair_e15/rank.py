"""Fit review priorities with discovery labels only, one model per panel."""

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import gzip
import json
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from theory.transfer import MODELS, load


def read_features(work, panel, model):
    stage = "holdreview" if panel == "reserved" else panel + "sweep"
    with gzip.open(work / f"{stage}_{model}.map.gz", "rt") as f:
        return [
            (panel, model, s["db"], s["id"], *s["features"])
            for s in map(json.loads, f)
            if "pair" in s
        ]


def dump(path, values):
    data = "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in values)
    path.write_bytes(gzip.compress(data.encode(), mtime=0))


def fit(task):
    from sklearn.ensemble import RandomForestRegressor

    train, test = task
    forest = RandomForestRegressor(
        n_estimators=200,
        min_samples_leaf=10,
        random_state=11,
        bootstrap=True,
        max_features=1.0,
        n_jobs=1,
    )
    forest.fit([row[4:] for row, y in train], [y for row, y in train])
    preds = forest.predict([row[4:] for row in test])
    return [(*row[:4], round(float(pred), 12)) for row, pred in zip(test, preds, strict=True)]


def tasks(features):
    for model in MODELS:
        for panel in ["bird", "spider"]:
            truth = {}
            for r in load(panel, model):
                if "pair" in r:
                    a = r["pair"]["answers"]
                    truth[r["db"], r["id"]] = int(a["Q"][0] == r["reference"]) - int(
                        a["I"][0] == r["reference"]
                    )
            origins = [
                (row, truth.pop(tuple(row[2:4]))) for row in features if row[:2] == [panel, model]
            ]
            assert not truth
            for db in sorted({row[2] for row, y in origins}):
                yield (
                    [(row, y) for row, y in origins if row[2] != db],
                    [row for row, y in origins if row[2] == db],
                )
            if panel == "bird":
                targets = [row for row in features if row[:2] == ["reserved", model]]
                assert not {r[2] for r in targets} & {r[2] for r, y in origins}
                yield origins, targets


def run(root, workers):
    with gzip.open(root / "features.jsonl.gz", "rt") as f:
        features = list(map(json.loads, f))
    with ProcessPoolExecutor(workers) as pool:
        pred = sorted(row for block in pool.map(fit, tasks(features)) for row in block)
    assert len(pred) == len(features) == len(set(row[:4] for row in pred))
    dump(root / "forest.jsonl.gz", pred)
    print("Out-of-database scores", len(pred))


if __name__ == "__main__":
    dest = Path(sys.argv[1])
    if len(sys.argv) > 3:
        dump(
            dest / "features.jsonl.gz",
            [
                r
                for m in MODELS
                for k in ("bird", "spider", "reserved")
                for r in read_features(Path(sys.argv[3]), k, m)
            ],
        )
    run(dest, int(sys.argv[2]))
