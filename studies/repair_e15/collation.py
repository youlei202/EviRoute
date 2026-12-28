"""Exploratory sensitivity of the 20 zero-row Spider reference groups.

Replay string equality with SQLite's built-in NOCASE. Never replace labels.
No question text, actual cells, or SQL are included in the exported CSV.
"""

import csv
import re
import sys
from pathlib import Path
from contextlib import closing
from collect import p, observe, MODELS
from theory.transfer import load
from studies.repair_e14 import receipts

# This is specific to the 20 inspected references. Match a standalone
# equality followed by one quoted string, including SQLite DQS syntax.
LITERAL = re.compile(r"""(?<![!<>=])=(\s*)('[^']*'|"[^"]*")""")


def replay(work):
    refs = list(p.read(work / "spider/gold.jsonl"))
    results = {}
    for m in MODELS:
        maps, info, wanted = receipts.mappings("spider", m)
        gen = receipts.generation("spider", m, info, wanted)
        extra = p.read(p.ROOT / "decisions" / f"spider_{m}.jsonl.gz")
        for s, record, layout, z in zip(
            load("spider", m), receipts.base("spider", m), maps, extra, strict=True
        ):
            if "pair" not in s or s["pool"][0][2] or s["reference"] is None or s["reference_rows"]:
                continue
            i, db = s["id"], s["db"]
            group = s["verified_group"]
            sql = refs[i]["query"]
            if group not in results:
                variant, n = LITERAL.subn(r"=\1\2 COLLATE NOCASE", sql)
                assert n <= 2, (group, sql)
                with closing(p.snapshot(p.dbpath(work, "spider", db))) as cx:
                    old = observe(cx, None, sql)[0]
                    new = observe(cx, None, variant)[0]
                    assert old["label"] and not old["rows"] and new["label"]
                results[group] = (sql, n, new, old)
            check, n, new, old = results[group]
            assert check == sql
            action = layout["pair"]["ids"]["Q"]
            q = (
                record["pair"]["steps"]["profile"]["sql"]
                if action == "frozen"
                else gen[action]["sql"]
            )
            obs = receipts.observations(record, z)
            choice = (obs[q]["label"] if q else None) or obs[record["pair"]["initial"]]["label"]
            lost = s["pair"]["answers"]["Q"][0] != s["reference"]
            assert bool(lost) == bool(choice != old["label"])
            yield [m, db, group, i, n, new["rows"], int(lost), int(choice == new["label"])]
    assert len(results) == 20


if __name__ == "__main__":
    rows = list(replay(Path(sys.argv[1])))
    assert len(rows) == 55
    with Path(sys.argv[2]).open("w") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            "model db group id changed_sql nocase_rows original_loss matches_nocase".split()
        )
        writer.writerows(rows)
    print("affected groups", len(set(x[2] for x in rows if x[5])))
    print([x for x in rows if x[6]])
