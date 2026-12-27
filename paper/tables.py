"""One row per panel and model for each table, one row per mark in the plots."""
from collections import defaultdict
import csv
import json
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

from evidence import (GROUPS, STUDIES, compare, fixed_comparison, load, score,
                      screen, substitution)
from supplement import run as paired_average


def total(rows, arm):
    return sum(score.hit(row, arm) for row in rows)


def paired_counts(rows, arm, base):
    diff = [score.hit(row, arm) - score.hit(row, base) for row in rows]
    return {f"{arm}_vs_{base}_gains": diff.count(1), f"{arm}_vs_{base}_losses": diff.count(-1)}


def cost(rows):
    result = {}
    for field, arms, digits in (("sql", "MQC", 4), ("tokens", "IMQC", 2)):
        for arm in arms:
            result[f"{arm}_{field}"] = round(mean(x["hits"][arm][field] for x in rows), digits)
    return result


def build():
    files = defaultdict(list)
    sizes = json.loads((STUDIES / "repair_e14/dimensions.json").read_text())
    matched = []
    for panel, model in GROUPS:
        records, full, pairs = load(panel, model)

        def add(name, **fields):
            files[name].append(dict(panel=panel, model=model, **fields))

        for r in full:
            matched.append(dict(panel=panel, model=model, task="main", db=r["db"],
                                source=r["source"], id=r["id"],
                                **{a: score.hit(r, a) for a in score.MAIN}))
        add("workload", n=len(full), databases=len({r["db"] for r in full}),
            unique_references=len({(r["db"], r["verified_group"]) for r in records}),
            unverifiable=sum(not r["verified"] for r in full),
            ordered_references=sum(r["ordered_ref"] for r in records))
        for arm in score.MAIN:
            add("full_costs", arm=arm, correct=total(full, arm),
                returned=sum(r["hits"][arm]["label"] is not None for r in full),
                mean_sql=round(mean(r["hits"][arm]["sql"] for r in full), 4),
                mean_tokens=round(mean(r["hits"][arm]["tokens"] for r in full), 2))
        for r in records:
            case = r.get("pair", {}).get("example")
            if case:
                sizes_used = r["pair"]["sizes"]
                add("table1_rentals", id=r["id"], q_fields=sizes_used["q"],
                    c_fields=sizes_used["c"], shared=sizes_used["both"],
                    **{a: f"{case[a][0]}, {case[a][1]}" for a in "QBC"})
        screen_rows = [screen(r) for r in records]
        add("table2_eligibility", n=len(full),
            **{k: sum(row[k] for row in screen_rows) for k in screen_rows[0]})

        split = substitution(pairs, False)
        comparisons = ("MI", "QM", "BQ", "CB", "CI")
        add("table3_agreement", n=len(pairs), **{a: total(pairs, a) for a in "IMQBC"},
            **{k: v for a, b in comparisons for k, v in paired_counts(pairs, a, b).items()},
            changed=split["changed_set"], D=split["max_recoverable"])
        shared = [x for x in pairs if x["strict_wrong"]]
        wrong = sum(x["verified"] and not score.hit(x, "I") for x in pairs)
        assert not total(shared, "I")
        add("table4_shared_errors", wrong=wrong, shared=len(shared), **compare(shared, "C", "M"))

        bound = substitution(full, True)
        add("table5_samplers", **{a: total(full, "safe_" + a) for a in "QBC"},
            **compare(full, "safe_C", "safe_Q", adjusted=True), changed=bound["changed_set"],
            D=bound["max_recoverable"], bound_pp=bound["max_recoverable_pp"],
            **{k: bound[k] for k in ("set_gain", "set_loss", "order_gain", "order_loss")})
        for base in ("safe_C", "joint"):
            add("table6_displays", **compare(full, "selective", base, adjusted=True))
        add("table7_costs", n=len(pairs), **cost(pairs))

        if (panel, model) == ("spider", "Gemma31B"):
            for a, b in comparisons:
                add("figure1_paired", **compare(pairs, a, b))
        nonempty = [x for x in pairs if not x["empty"]]
        for base in ("M", "I"):
            add("figure2_nonempty", **compare(nonempty, "C", base))
        for a, b in (("Q", "M"), ("C", "M"), ("safe_C", "safe_Q")):
            add("figure3_workloads", **compare(full, a, b, adjusted=a == "safe_C"))

        # Supplementary checks in the text keep their own populations.
        empty = [x for x in pairs if x["empty"]]
        for name, part in (("agree", pairs), ("empty", empty), ("nonempty", nonempty)):
            for a, b in (("C", "Q"), ("C", "M"), ("C", "I"), ("Q", "M"),
                         ("joint", "I"), ("joint", "C")):
                add("agreement_contrasts", subset=name,
                    **compare(part, a, b, adjusted=a == "joint"))
            add("review_path", subset=name, **score.breakdown(part, "C", "M"))
        if model == "Gemma31B":
            add("fixed_drafts", **fixed_comparison(nonempty))
        add("repeatability", **score.repeat(full, True))
        add("field_changes", subset="main", **bound)
        add("field_changes", subset="agree", **split)
        for fits in (True, False):
            part = [r for r in full if bool(sizes[panel][r["db"]]["fits"]) == fits]
            if fits:
                assert all(not x["set_visible"] and x["kind"] != "set" for x in part)
            add("schema_size", fits=int(fits), databases=len({r["db"] for r in part}),
                **compare(part, "safe_C", "safe_Q"))
        skip = {"bird": {"world", "music_tracker"}, "spider": {"address_1"}}[panel]
        for name, part in (("no_shared", [x for x in full if x["db"] not in skip]),
                           ("no_drift", [x for x in full if not x["drift"]]),
                           ("verified", [x for x in full if x["verified"]])):
            add("sensitivity", subset=name, **compare(part, "safe_C", "safe_Q", adjusted=True))
    with TemporaryDirectory() as work:
        folder = Path(work)
        score.save(folder / "records.csv", matched)
        paired_average(folder)
        for name in ("overlap", "paired_average"):
            with (folder / (name + ".csv")).open(newline="") as fp:
                files[name] = list(csv.DictReader(fp))
    return files
