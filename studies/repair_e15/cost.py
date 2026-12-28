"""Measure probe time on the same histories, independently of scoring."""

import csv
import sys
import time
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from collect import p, MODELS, FULL


def measure(work, panel, model):
    hold = panel == "reserved"
    stage = "holdreview" if hold else panel + "sweep"
    records = p.read(work / f"{stage}_{model}.map.gz")
    items = p.read(work / panel / "public.jsonl")
    groups = defaultdict(list)
    for r, item in zip(records, items, strict=True):
        if "pair" in r:
            groups[r["db"]].append((r, item))
    for db, g in groups.items():
        with closing(p.snapshot(p.dbpath(work, panel, db))) as cx:
            for r, item in g:
                p.inv.TABLES, p.inv.WIDTH = 6, 24
                # Q never reads drafts. Measure all Q probes, even if a policy stops.
                sql, plan = p.sample_only(item, {"raw": [], "prefix": []})
                prior = r["caps"][FULL]["logs"]["Q"]
                timings = []
                for turn in range(4):
                    start = time.perf_counter_ns()
                    rows, info = p.probe(cx, item["schema"], sql)
                    elapsed = time.perf_counter_ns() - start
                    assert all(info[k] == prior[k] for k in ("rows", "sql_sha", "digest", "failed"))
                    if turn:
                        timings.append(elapsed)
                masked = None
                if hold:
                    # In the control M the same unavailable text is shown
                    # regardless of the result of the charged compound probe.
                    compound, _ = p.inv.request(
                        item, {"prefix": [dict(sql=q) for q in r["pair"]], "raw": r["raw"]}
                    )
                    _, masked = p.probe(cx, item["schema"], compound)
                yield dict(
                    panel=panel,
                    model=model,
                    id=r["id"],
                    empty=r["features"][0],
                    rows=info["rows"],
                    ticks=info["ticks"],
                    failed=int(info["failed"]),
                    ns1=timings[0],
                    ns2=timings[1],
                    ns3=timings[2],
                    mask_failed=int(masked["failed"]) if masked else "",
                )


if __name__ == "__main__":
    out = Path(sys.argv[2])
    with out.open("x") as f:
        writer = None
        for panel in ("bird", "spider", "reserved"):
            for m in MODELS:
                rows = list(measure(Path(sys.argv[1]), panel, m))
                if not writer:
                    writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
                    writer.writeheader()
                writer.writerows(rows)
                f.flush()
                print(panel, m, len(rows), sum(x["failed"] for x in rows), flush=True)
