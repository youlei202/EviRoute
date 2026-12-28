"""One-way scoring and private-to-portable conversion for the replication."""

import json
import sys
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from collections import defaultdict, Counter

from collect import HERE, MODELS, FULL, p, observe
from rank import dump
from theory.transfer import load
from studies.repair_e14 import receipts as old


def seal(work):
    # This gate precedes reference execution, including a complete match on
    # every precommitted review id. Machine-readable hashes travel separately.
    files = [
        HERE / "PLAN.md",
        HERE / "protocol.sha256",
        HERE / "rank.sha256",
        HERE / "data/features.jsonl.gz",
        HERE / "data/forest.jsonl.gz",
        work / "prepare/reserved/manifest.json",
    ]
    for model in MODELS:
        files += [work / f"holdreview_{model}.{suffix}.gz" for suffix in ("sealed", "map")]
        for g in ("holddraft", "holdreview"):
            stem = work / f"{g}_{model}_0.json"
            n = json.loads(stem.read_text())["shards"]
            files += [
                work / f"{g}_{model}_{i}.{ext}" for i in range(n) for ext in ("json", "jsonl")
            ]
        allrows = list(p.read(work / f"holdreview_{model}.sealed.gz"))
        assert len(allrows) == 1829
        for r in allrows:
            if "pair" in r:
                assert set(r["decisions"]) == set(r["hashes"])
                assert set(r["caps"][FULL]["ids"]) == {"C", "Q"}
    target = work / "pre_score.json"
    digests = {x.name: p.checksum(x) for x in files}
    assert len(digests) == len(files)
    p.packet(target, digests)
    print("sealed predictions", p.checksum(target), flush=True)


def reference(arg):
    work, db, group = arg
    with closing(p.snapshot(p.dbpath(work, "reserved", db))) as cx:
        return [
            dict(id=r["id"], db=db, key=p.digest(r["query"]), **observe(cx, None, r["query"])[0])
            for r in group
        ]


def score(work, workers):
    seal(work)
    dest = work / "reserved/refs.gz"
    if dest.exists():
        return list(p.read(dest))
    path = work / "reserved/gold.jsonl"
    assert (
        p.checksum(path)
        == json.loads((work / "prepare/reserved/manifest.json").read_text())["gold"]
    )
    groups = defaultdict(list)
    for r in p.read(path):
        groups[r["db"]].append(r)
    tasks = [
        (work, db, g[z : z + 4])
        for z in range(0, max(map(len, groups.values())), 4)
        for db, g in groups.items()
        if z < len(g)
    ]
    with ProcessPoolExecutor(workers) as pool:
        refs = sorted(
            (r for rows in pool.map(reference, tasks) for r in rows), key=lambda r: r["id"]
        )
    assert [r["id"] for r in refs] == list(range(1829))
    dump(dest, refs)
    print("reference failures", Counter(r["failure"] for r in refs), flush=True)
    return refs


def reserved(work, model, refs):
    groups = {}
    for s, y in zip(p.read(work / f"holdreview_{model}.sealed.gz"), refs, strict=True):
        assert (s["id"], s["db"]) == (y["id"], y["db"])
        labels = {}

        def code(x):
            return labels.setdefault(x, len(labels) + 1) if x is not None else None

        observed = s["observed"]
        pre = list(dict.fromkeys(s["raw"]))[:2]
        pool = [[code(observed[q]["label"]), observed[q]["cols"], observed[q]["rows"]] for q in pre]
        eligible = len(pool) == 2 and pool[0][0] and pool[0][:2] == pool[1][:2]
        assert bool(eligible) == ("pair" in s)
        r = dict(
            id=s["id"],
            db=s["db"],
            pool=pool,
            group=groups.setdefault((s["db"], y["key"]), len(groups)),
            reference=code(y["label"]),
            reference_rows=y["rows"],
        )
        if eligible:
            branch = s["caps"][FULL]
            ans = {"I": [pool[0][0], 2, sum(s["draft_tokens"])]}
            for arm, token in {"M": s["mask"], **branch["ids"]}.items():
                sent = s["decisions"][token]
                q = sent["sql"]
                v = code(observed[q]["label"]) if q else None
                ans[arm] = [
                    v or pool[0][0],
                    3 + int(bool(q and q not in pre)),
                    sum(s["draft_tokens"]) + sent["request_tokens"] + sent["output_tokens"],
                ]
            r.update(
                d=branch["d"], answers=ans, failed=sum(x["failed"] for x in branch["logs"].values())
            )
        yield r


def sweep(work, panel, m):
    src = work / f"{panel}sweep_{m}.sealed.gz"
    refs = p.read(p.OLD / panel / "references.jsonl.gz")
    extra = p.read(p.ROOT / "decisions" / f"{panel}_{m}.jsonl.gz")
    for s, base, y, r, z in zip(
        p.read(src), load(panel, m), refs, old.base(panel, m), extra, strict=True
    ):
        assert len({(v["id"], v["db"]) for v in (s, base, y, r, z)}) == 1
        assert ("pair" in base) == ("pair" in s)
        if "pair" not in s:
            continue
        obs = old.observations(r, z)
        out = {}
        for cap, row in s["caps"].items():
            values = {}
            for arm, token in row["ids"].items():
                if token.startswith("old"):
                    label = base["pair"]["answers"][token[3:]][0]
                    v = int(label == base["reference"])
                else:
                    q = s["decisions"][token]["sql"]
                    result = (obs[q] if q in obs else s["observed"][q])["label"] if q else None
                    delivered = result or obs[s["pair"][0]]["label"]
                    assert delivered is not None
                    v = int(delivered == y["label"])
                values[arm] = v
            if row["d"]:
                assert set(values) == {"Q", "C"}
            if s["features"][0]:
                assert "Q" in values
            if cap == FULL:
                assert row["d"] == (base["pair"]["kind"] == "set")
                assert all(
                    v == int(base["pair"]["answers"][a][0] == base["reference"])
                    for a, v in values.items()
                )
            out[cap] = [
                row["d"],
                values.get("Q"),
                values.get("C"),
                sum(x["failed"] for x in row["logs"].values()),
            ]
        yield [s["id"], out]


if __name__ == "__main__":
    work = Path(sys.argv[1])
    target = Path(sys.argv[2])
    if sys.argv[3] == "reserved":
        refs = score(work, int(sys.argv[4]))
        for m in MODELS:
            dump(target / f"reserved_{m}.jsonl.gz", reserved(work, m, refs))
    else:
        for m in MODELS:
            panel = sys.argv[3]
            dump(target / f"{panel}_{m}.jsonl.gz", sweep(work, panel, m))
