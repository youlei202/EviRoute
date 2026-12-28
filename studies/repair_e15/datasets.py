"""Reconstruct the original panels and the reserved split without using outcomes."""

import json
import sys
from pathlib import Path
from collections import Counter

ROOT = Path(__file__).resolve().parent
OLD = ROOT.parent / "repair_e13"
sys.path.insert(0, str(OLD))
import panels

original = panels.draw


def prepare(work, panel):
    reserved = panel == "reserved"
    source = "bird" if reserved else panel
    manifest = json.loads((OLD / source / "manifest.json").read_text())
    _, excluded = original(work, source)
    assert excluded == manifest["reserved"]
    if reserved:
        todo = [
            (i, s)
            for i, s in enumerate(map(json.loads, (work / "train.jsonl").open()))
            if s["db_id"] in excluded
        ]
        assert len(todo) == 1829 and Counter(r["db_id"] for i, r in todo) == excluded
        assert not {i for i, r in todo}.intersection(manifest["source_ids"])
        panels.draw = lambda p, k: (todo, {})
    else:
        panels.draw = original
    panels.HERE = work / "prepare"
    panels.HERE.mkdir(exist_ok=True)
    file = "spider.zip" if source == "spider" else "train_databases.zip"
    meta = json.loads((OLD / "sources.json").read_text())
    assert panels.checksum(work / file) == meta["nested" if source == "bird" else file]["sha256"]
    panels.prepare(work, panel)
    info = json.loads((panels.HERE / panel / "manifest.json").read_text())
    assert not info["delimiters"], info["delimiters"]
    if reserved:
        prior = {
            v["db_sha"]
            for k in ("bird", "spider")
            for v in json.loads((OLD / k / "manifest.json").read_text())["databases"].values()
        }
        print(
            "common database snapshots",
            [k for k, v in info["databases"].items() if v["db_sha"] in prior],
        )
        assert not prior.intersection(v["db_sha"] for v in info["databases"].values())
        dest = work / "holddraft.jsonl"
        if not dest.exists():
            dest.symlink_to(work / panel / "draft.jsonl")
    else:
        assert info == manifest
    print(panel, "inputs checked", info["draft"])


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(), sys.argv[2])
