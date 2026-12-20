"""Reconcile anonymous votes into a side report. Never write into any study folder."""

import csv
import json
import sys
from collections import Counter, defaultdict
from copy import deepcopy
from itertools import product
from pathlib import Path

sys.dont_write_bytecode = True
D = Path(__file__).resolve().parents[1]
ROOT = D.parents[1]
sys.path.insert(0, str(ROOT / "studies"))
from phase5_review import FIELDS, load, reconcile, require, validate
from phase5_review_pairs import analyze, summarize


def write_csv(path, rows, cols=None):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, cols or list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def interval(row, k):
    return tuple(int(row[side][k]) for side in ("lower", "upper"))


def show(v):
    lo, hi = v
    return str(lo) if lo == hi else f"{lo}–{hi}"


def both_bounds(scores, metric):
    return tuple(sum(interval(r, metric)[i] for r in scores) for i in (0, 1))


def weighted(bc, k, weight):
    groups = defaultdict(list)
    for b, c in bc:
        bx, cx = interval(b, k), interval(c, k)
        groups[b[weight]].append((cx[0] - bx[1], cx[1] - bx[0]))
    return tuple(
        sum(sum(t[i] for t in group) / len(group) for group in groups.values())
        / len(groups)
        for i in (0, 1)
    )


def sanity(i, votes, packets):
    # Report logical contradictions independently of any answer key.
    flags = []
    identical = defaultdict(list)
    for anon, v in votes.items():
        p = packets[anon]
        calls = {r["id"]: r for r in p["observations"] if r["result"]["ok"]}
        refs = p["citations"]

        def flag(k, why, anon=anon):
            flags.append({"reviewer": i, "id": anon, "metric": k, "issue": why})

        if set(calls) == {1} and {v["F"], v["first"]} == {"0", "1"}:
            flag("first/F", "Only call 1 succeeded but firm first and F differ")
        if 1 not in calls and v["first"] == "1":
            flag("first", "Call 1 failed")
        if v["first"] == "1" and refs == [1] and v["cited"] == "0":
            flag(
                "first/cited",
                "Only call 1 cited, judged sufficient for first and insufficient for cited",
            )
        if v["cited"] == "1" and refs == [1] and v["first"] == "0":
            flag(
                "first/cited",
                "Only call 1 cited, judged sufficient for cited and insufficient for first",
            )
        for k, obs in (
            ("first", [p["observations"][0]]),
            ("F", list(calls.values())),
            ("cited", [calls.get(t) for t in refs]),
        ):
            if k == "cited" and not (refs and all(obs)):
                continue
            h = (k, json.dumps([p["report"], obs], sort_keys=True))
            if v[k] != "?":
                identical[h].append((anon, v[k]))
    for (k, _), lst in identical.items():
        if len({v for _, v in lst}) > 1:
            for anon, v in lst:
                flags.append(
                    {
                        "reviewer": i,
                        "id": anon,
                        "metric": k,
                        "issue": "Identical materials received opposite definitive votes within this queue",
                    }
                )
    return flags


def run(out):
    scores, keys, queues = load()
    before = deepcopy(scores)
    votes = {i: validate(D / "reviewers" / i / "votes.csv", queues[i]) for i in "12"}
    flags = [f for i in "12" for f in sanity(i, votes[i], queues[i])]
    details = reconcile(scores, keys, votes)
    require(len(details) == 705, "Must review 235 × 3 fields")
    require(len({(r["slot"], r["metric"]) for r in details}) == 705, "Duplicate vote")
    for row in details:
        slot, k = row["slot"], row["metric"]
        old, r = before[slot], scores[slot]
        row.update(
            panel=r["panel"],
            model=r["model"],
            arm=r["arm"],
            originally_pending=int(k in old["pending"]),
            original=show(interval(old, k)),
            reviewed=show(interval(r, k)),
            Y_original=show(interval(old, "Y")),
            Y_reviewed=show(interval(r, "Y")),
            tools1=votes["1"][row["review1"]]["supporting_tool_ids"],
            tools2=votes["2"][row["review2"]]["supporting_tool_ids"],
        )
    for slot, r in scores.items():
        old = before[slot]
        if not old["pending"]:
            require(old == r, slot)
        require(all(old[k] == r[k] for k in ("format", "metrics", "evidence")), slot)
        for k in (*FIELDS.values(), "Y", "valid_ok", "decision_ok"):
            a, b = interval(old, k)
            c, d = interval(r, k)
            require(a <= c <= d <= b, slot)
            if k in FIELDS.values() and a != b:
                field = next(key for key, val in FIELDS.items() if val == k)
                x, y = [votes[i][anon][field] for i, anon in zip("12", r["review_ids"])]
                exp = (int(x), int(y)) if x == y and x != "?" else (0, 1)
                require(exp == (c, d), f"Unexpected reconciliation {slot} {k}")
        for side in ("lower", "upper"):
            v = r[side]
            require(
                v["Y"]
                == bool(v["decision_ok"] and v["valid_ok"] and v["citations_ok"]),
                slot,
            )
    fields = []
    for k in (*FIELDS.values(), "Y"):
        sub = [r for r in details if r["metric"] == k and r["originally_pending"]]
        priority = [t for t in before.values() if k in t["pending"]]
        counts = Counter((r["vote1"], r["vote2"]) for r in sub)
        n = len(priority)
        after = Counter(show(interval(scores[t["slot"]], k)) for t in priority)
        require(after["1"] + after["0"] + after["0–1"] == n, k)
        fields.append(
            {
                "field": k,
                "pending_before": n,
                "confirmed_yes": after["1"],
                "confirmed_no": after["0"],
                "pending_after": after["0–1"],
                "opposed": sum(counts[a, b] for a, b in [("0", "1"), ("1", "0")])
                if k != "Y"
                else "",
                "uncertain": sum(v for pair, v in counts.items() if "?" in pair)
                if k != "Y"
                else "",
            }
        )
    discrepancies = [
        r for r in details if r["status"] in ("disagree", "uncertain", "check_fixed")
    ]
    pending = []
    for slot, r in scores.items():
        if not r["pending"]:
            continue
        old = before[slot]
        tier = (
            1
            if r["panel"] == "main" and r["arm"] == "B" and "Y" in r["pending"]
            else (
                2
                if r["panel"] == "main" and r["arm"] == "B" and "F" in r["pending"]
                else (3 if "Y" in r["pending"] else 4)
            )
        )
        pending.append(
            {
                "priority": tier,
                "slot": slot,
                "model": r["model"],
                "arm": r["arm"],
                "panel": r["panel"],
                "open_before": " ".join(old["pending"]),
                "open_now": " ".join(r["pending"]),
                "id1": r["review_ids"][0],
                "id2": r["review_ids"][1],
            }
        )
    pending.sort(key=lambda t: (t["priority"], t["slot"]))
    paired = analyze(scores)
    summaries = summarize(paired)
    groups = []
    diffs = []
    for panel, model in product(
        ("main", "sensitivity"), ("Qwen3.6-27B", "gpt-oss-120b")
    ):
        cohort = [
            s for s, r in before.items() if (r["panel"], r["model"]) == (panel, model)
        ]
        for arm in "ABCD":
            slots = [s for s in cohort if before[s]["arm"] == arm]
            agg = {"panel": panel, "model": model, "arm": arm, "n": len(slots)}
            for name, data in [("original", before), ("reviewed", scores)]:
                rows = [data[s] for s in slots]
                agg[name + "_pending"] = sum(bool(r["pending"]) for r in rows)
                for k in (*FIELDS.values(), "Y"):
                    agg[name + "_" + k] = show(both_bounds(rows, k))
            groups.append(agg)
        for k in ("F", "Y"):
            rec = {"panel": panel, "model": model, "metric": k}
            for name, data in [("original", before), ("reviewed", scores)]:
                pairs = [
                    (data[s], data[s[:-1] + "C"])
                    for s in cohort
                    if data[s]["arm"] == "B"
                ]
                for w in ("state", "request"):
                    lo, hi = weighted(pairs, k, w)
                    rec[f"{name}_{w}_lo_pp"] = f"{lo * 100:.2f}"
                    rec[f"{name}_{w}_hi_pp"] = f"{hi * 100:.2f}"
            diffs.append(rec)
    out.mkdir(exist_ok=False)
    write_csv(out / "fields.csv", fields)
    write_csv(out / "all_votes.csv", details)
    write_csv(out / "exceptions.csv", discrepancies, list(details[0]))
    write_csv(
        out / "vote_consistency.csv", flags, ["reviewer", "id", "metric", "issue"]
    )
    write_csv(
        out / "pending.csv",
        pending,
        [
            "priority",
            "slot",
            "model",
            "arm",
            "panel",
            "open_before",
            "open_now",
            "id1",
            "id2",
        ],
    )
    write_csv(out / "groups.csv", groups)
    write_csv(out / "pair_outcomes.csv", paired)
    write_csv(out / "pair_counts.csv", summaries)
    write_csv(out / "deltas.csv", diffs)
    print(
        "Counts:",
        fields,
        "\nFlags:",
        len(flags),
        "\nField status:",
        Counter(row["status"] for row in details),
    )
    print(
        "Open cases:",
        len(pending),
        "\nPriority:",
        Counter(r["priority"] for r in pending),
    )
    print("Main B:", [r for r in groups if r["panel"] == "main" and r["arm"] == "B"])


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "comparison"
    if not name.isidentifier() or name in ("reviewers", "checks"):
        raise ValueError(name)
    run(D / name)
