"""Re-execute one reference query per active discovery group on frozen snapshots."""

import csv
import json
from collections import defaultdict, Counter
from contextlib import closing
from pathlib import Path
import sys
from collect import p, observe, MODELS
from theory import transfer as tr


def audit(work, panel, report):
    active = defaultdict(list)
    for model in MODELS:
        for r in tr.load(panel, model):
            t = tr.observe(r)
            if t and t.active:
                active[t.key].append(r["id"])
    before = list(p.read(p.OLD / panel / "references.jsonl.gz"))
    src = work / panel
    sql = list(p.read(src / "gold.jsonl"))
    pub = list(p.read(src / "public.jsonl"))
    for (db, group), ids in sorted(active.items()):
        targets = {sql[i]["query"] for i in ids}
        assert len(targets) == 1
        query = targets.pop()
        assert all(sql[i]["db"] == db and before[i]["query_sha"] == p.digest(query) for i in ids)
        assert len({before[i]["label"] for i in ids}) == 1
        with closing(p.snapshot(p.dbpath(work, panel, db))) as cx:
            now, _ = observe(cx, None, query)
        old = before[ids[0]]
        same = now["label"] == old["label"]
        print(
            json.dumps(
                dict(
                    panel=panel,
                    db=db,
                    group=group,
                    items=sorted(set(ids)),
                    questions=[pub[i]["question"] for i in sorted(set(ids))],
                    sql=query,
                    previous=old["failure"],
                    current=now["failure"],
                    rows=now["rows"],
                ),
                ensure_ascii=False,
            ),
            file=report,
        )
        yield [
            panel,
            db,
            group,
            len(ids),
            len(set(ids)),
            int(same),
            old["failure"],
            now["failure"],
            now["rows"],
            int(now["label"] is not None and same and now["order"] == old["order"]),
        ]


if __name__ == "__main__":
    work, target = map(Path, sys.argv[1:])
    with (work / "active_private.jsonl").open("w") as private:
        rows = [r for k in ("bird", "spider") for r in audit(work, k, private)]
    assert len(rows) == 157 and sum(r[3] for r in rows) == 240
    print(Counter((s[0], s[5], s[6], s[7]) for s in rows))
    with target.open("w") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            "panel db group histories requests same_bag_status prior_failure replay_failure rows same_order".split()
        )
        writer.writerows(rows)
