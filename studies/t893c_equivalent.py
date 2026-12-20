"""Supplemental evidence equivalence and common decision-rule replay.

Reviewers see report, schema, successful and failed results, SQL and cited
tool IDs. The compact keyed decisions carry no answer to the collector.
"""

from collections import defaultdict
from pathlib import Path

import t893c as run
import t893c_fixed as fixed
from t73_catalog import emit, require
from t893c_decision import decide
from t893c_review import inventory, read
from t893c_score import score
from t893c_semantics import audit
from t893c_sensitivity import review_packets


def normalized():
    cases = inventory()
    for slot, trace in fixed.records().items():
        cases[slot] = {**trace, "case": trace["case"].removeprefix("fixed.")}
    return cases


def counts():
    n = {}
    for kind in run.ALL:
        with run.snapshot(kind) as (_, tasks, _):
            for case, t in tasks.items():
                n[case] = len(t.compile().branches)
    return n


def automatic(k, trace):
    # Do not inspect the model's final submission, even if present.
    steps = [x for x in trace["steps"] if "id" in x]
    action = decide(k, [s["reply"] for s in steps])
    return {"steps": [*steps, {"action": {"submit": action}}]}


def review(trace, truth, judgement, k):
    strict = score(trace, truth)
    F, cited = strict["F"], strict["citations_ok"]
    if judgement:
        require(not F and trace["arm"] in "AB", "unexpected review override")
        F = judgement["F"]
        cited = judgement["cited"]
        require(
            type(F) is bool and type(cited) is bool and (F or not cited),
            "invalid review",
        )
    Y = cited and strict["decision_ok"] and strict["valid_ok"]
    simulated = automatic(k, trace)
    auto = score(simulated, truth)
    return {
        "strict_F": strict["F"],
        "strict_Y": strict["Y"],
        "F": F,
        "cited": cited,
        "Y": Y,
        "decision_and_set": strict["decision_ok"] and strict["valid_ok"],
        "no_tool": not any("id" in x for x in trace["steps"]),
        "no_success": not any(s.get("reply", {}).get("ok") for s in trace["steps"]),
        "auto_Y": auto["Y"],
        "auto_unsupported": simulated["steps"][-1]["action"]["submit"]["decision"]
        == "unknown",
    }


def evaluate():
    records = normalized()
    truth = read(run.PREV / "checks.json")
    extra = review_packets(records, truth)
    decisions = read(Path(__file__).with_name("t893c_equivalent.json"))
    require({x["id"] for x in extra.values()} == decisions.keys(), "unreviewed records")
    size = counts()
    rows = {}
    by_group = defaultdict(list)
    extra_sql = defaultdict(dict)
    for slot, t in sorted(records.items()):
        case = t["case"]
        repeat = slot.startswith("oss-fixed.")
        if repeat and t["arm"] == "B":
            for s in t["steps"]:
                if s.get("reply", {}).get("ok"):
                    extra_sql[case][slot + "-" + str(s["id"])] = s["action"]["sql"]
        item = decisions[extra[slot]["id"]] if slot in extra else None
        r = review(t, truth[case], item, size[case])
        rows[slot] = r
        group = t["profile"] + ("-fixed" if repeat else "") + "-" + t["arm"]
        by_group[group].append(r)
    require(
        len(by_group) == 10 and all(len(rs) == 9 for rs in by_group.values()),
        "missing group",
    )
    pairs = {}
    for pref in ("q36", "oss", "oss-fixed"):
        prefix = pref + ("-" if pref != "oss-fixed" else ".")
        pairs[pref] = {}
        for field in ("F", "Y"):
            tab = {"B_only": [], "C_only": [], "both": [], "neither": []}
            for case in run.CASES:
                b, c = [rows[prefix + case + "-" + a][field] for a in "BC"]
                label = (
                    ("both" if c else "B_only") if b else ("C_only" if c else "neither")
                )
                tab[label].append(case)
            pairs[pref][field] = tab
    return {
        "summary": {
            g: {k: sum(x[k] for x in rs) for k in rs[0]} for g, rs in by_group.items()
        },
        "positions": rows,
        "pairs": pairs,
        "reviews": {k: x["id"] for k, x in extra.items()},
        "additional_sql": audit(extra_sql),
    }


if __name__ == "__main__":
    emit(evaluate())
