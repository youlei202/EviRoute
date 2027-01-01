"""Audit empty answers under equal-column scoring on fixed predictions.

The included histogram suffices for checking paired effects. Its optional
regeneration requires the original discovery logs and the sealed sweep
records, which contain the individual output widths omitted from the
portable EviRoute history files.
"""

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

from queue_audit import output_csv
from replay_budgets import WIDTHS

FILE = Path(__file__).parent / "data/empty_widths.csv"
ARMS = ["I", "M", *WIDTHS]


def collect(source, sweeps):
    sys.path.insert(0, str(source.resolve()))
    bins = Counter()
    from studies.repair_e14 import receipts as old
    from studies.repair_e16 import frontier as fr

    for panel in ["bird", "reserved"]:
        for model in ["32B", "Gemma31B"]:
            raw = (
                fr.tr.load(panel, model)
                if panel == "bird"
                else fr.ev.records(fr.ev.DATA / f"reserved_{model}.jsonl.gz")
            )
            data = [r for r in raw if ("pair" if panel == "bird" else "answers") in r]
            assert all(r["reference"] is None or r["reference_rows"] != 0 for r in data)
            print(panel, model, len(data), "no verifiable empty references")
    for model in ["32B", "Gemma31B"]:
        panel = "spider"
        maps, info, wanted = old.mappings(panel, model)
        gen = old.generation(panel, model, info, wanted)
        extra = old.read(old.ROOT / "decisions" / f"{panel}_{model}.jsonl.gz")
        refs = old.read(old.OLD / panel / "references.jsonl.gz")
        sealed = old.read(sweeps / f"{panel}sweep_{model}.sealed.gz")
        raw = fr.tr.load(panel, model)
        logged = dict(fr.ev.records(fr.ev.DATA / f"{panel}_{model}.jsonl.gz"))
        for s, b, y, r, z, x in zip(
            sealed, raw, refs, old.base(panel, model), extra, maps, strict=True
        ):
            assert len({(v["id"], v["db"]) for v in (s, b, y, r, z, x)}) == 1
            if "pair" not in s:
                continue
            i = b["id"]
            width = logged.pop(i)
            obs = old.observations(r, z)
            start = s["pair"][0]
            empty = b["pool"][0][2] == 0

            def delivered(q, obs=obs, start=start, new=s["observed"]):
                a = obs[q] if q in obs else new.get(q)
                return a if a and a["label"] is not None else obs[start]

            answers = {
                "I": obs[start],
                "M": delivered(r["pair"]["steps"]["masked"]["sql"]),
            }
            for arm in "QBC":
                token = x["pair"]["ids"][arm]
                q = (
                    r["pair"]["steps"]["profile"]["sql"]
                    if token == "frozen"
                    else gen[token]["sql"]
                )
                answers[arm] = delivered(q)
            for arm, o in answers.items():
                assert (o["label"] == y["label"]) == (
                    b["pair"]["answers"][arm][0] == b["reference"]
                )
            if empty:
                for cap in WIDTHS:
                    token = s["caps"][cap]["ids"]["Q"]
                    a = (
                        answers[token[3:]]
                        if token.startswith("old")
                        else delivered(s["decisions"][token]["sql"])
                    )
                    assert (a["label"] == y["label"]) == width[cap][1]
                    answers[cap] = a

            if y["label"] is not None and y["rows"] == 0:
                fields = [model, int(empty), y["cols"]]
                for arm in ARMS:
                    if arm not in answers:
                        fields.append("")
                    else:
                        ans = answers[arm]
                        fields.append(ans["cols"] if ans["label"] == y["label"] else 0)
                bins[tuple(fields)] += 1
            else:
                assert all(
                    a["label"] != y["label"] or a["cols"] == y["cols"]
                    for a in answers.values()
                )
        assert not logged
    fields = ["model", "empty", "reference_columns", *ARMS, "count"]
    return output_csv(fields, [(*k, f) for k, f in sorted(bins.items())])


def verify():
    by_model = Counter()
    changed = Counter()
    with FILE.open() as stream:
        for row in csv.DictReader(stream):
            n = int(row["count"])
            model = row["model"]
            by_model[model] += n
            ref = int(row["reference_columns"])
            relevant = ARMS if int(row["empty"]) else ARMS[:2]
            # Width zero encodes a bag mismatch. A matching bag must
            # also have reference width under the stricter score.
            cols = [int(row[a]) for a in relevant]
            changes = [int(x == ref) - int(x > 0) for x in cols]
            assert ref > 0 and len(set(changes)) == 1
            if changes[0]:
                changed[model] += n
    assert by_model == {"32B": 42, "Gemma31B": 35} and changed == {"32B": 1}
    print(
        "Spider histories with empty references",
        dict(by_model),
        "rescored",
        dict(changed),
    )
    print("Every paired effect is unchanged.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions.")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path)
    p.add_argument("--sweeps", type=Path)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    if args.source or args.sweeps or args.output:
        if not (args.sweeps and args.source):
            p.error("Both --source and --sweeps are needed for regeneration.")
        value = collect(args.source, args.sweeps)
        if args.output:
            args.output.write_text(value)
        else:
            assert FILE.read_text() == value
    verify()
