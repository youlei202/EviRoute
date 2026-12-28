"""Reference sensitivity without replacing a benchmark answer."""

import csv
import sys
from pathlib import Path
from collections import Counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from theory import transfer as tr


def run(folder):
    with (HERE / "data/flags.csv").open() as f:
        flagged = {(r["panel"], int(r["group"])) for r in csv.DictReader(f)}
    with (HERE / "data/lookups.csv").open() as f:
        audits = list(csv.DictReader(f))
    expected = {(r["panel"], r["db"], int(r["group"])) for r in audits}
    assert len(expected) == 157 and all(int(r["same_bag_status"]) for r in audits)
    assert flagged.issubset({(k, j) for k, d, j in expected})
    required = set()
    expanded = set()
    allgroups = set()
    out = []
    for panel in tr.PANELS:
        for model in tr.MODELS:
            worst = Counter()
            margin = Counter()
            wide = 0
            keep = 0
            for row in tr.load(panel, model):
                t = tr.observe(row)
                if t is None:
                    continue
                key = (panel, *t.key)
                allgroups.add(key)
                if t.active:
                    required.add(key)
                if t.active or t.c != t.q:
                    expanded.add(key)
                val = t.coefficient(row["reference"])
                margin[key] += val
                worst[key] += t.range()[0]
                keep += (panel, t.group) not in flagged
                wide += val - int(not t.different and t.c == row["reference"] and t.q != t.c)
            # Within a shared group, letting each history pick its own
            # adversarial answer can only overstate the actual damage.
            damage = sorted((margin[k] - worst[k] for k in margin), reverse=True)
            remain = sum(margin.values())
            count = 0
            for d in damage:
                if remain <= 0:
                    break
                remain -= d
                count += 1
            ok = sum(v for (k, db, j), v in margin.items() if (k, j) not in flagged)
            out.append((panel, model, sum(margin.values()), keep, ok, count, wide))
    assert required == expected
    folder.mkdir(exist_ok=True, parents=True)
    with (folder / "reference.csv").open("w") as f:
        tab = csv.writer(f, lineterminator="\n")
        tab.writerow(
            "panel model gap retained_n retained_gap min_changes_lower_bound drop_order_gap".split()
        )
        tab.writerows(out)
    with (folder / "joint_lookups.csv").open("w") as f:
        f.write("all,field_only,drop_order_too\n")
        f.write(f"{len(allgroups)},{len(required)},{len(expanded)}\n")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
