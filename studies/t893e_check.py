"""Bounded CPU falsification of the T8.9.3e decision lemma on public fixtures.
Only aggregate historical records and synthetic SQL are used, never held-out cases.
"""

import csv
import json
from collections import Counter
from hashlib import sha256
from itertools import product

import duckdb
import t75_join
import t81
from t73_catalog import ROOT, emit, require
from t81_check import connect, counts, independent_variants, inline
from t81_fixtures import cases
from t891_check import JOINS, MULT, install, render
from t893e_release import acquire, decide, screen

BASE = ROOT / "results/studies"
NAMES = {"I": "INNER", "L": "LEFT", "E": "SEMI"}
TAGS = {">": "GT", ">=": "GTE", "<": "LT", "<=": "LTE"}


def published():
    def load(p):
        return json.loads((BASE / p).read_bytes())

    with (BASE / "t71/decisions.csv").open(encoding="utf-8-sig") as fp:
        rows = list(csv.DictReader(fp))
    groups = load("t71/summary.json")["samples"]
    counts_by_window = {}
    for name, item in groups.items():
        labels = Counter(r["primary"] for r in rows if r["sample"] == name)
        require(
            labels == item["primary"] and sum(labels.values()) == item["reports"],
            "T7.1 labels",
        )
        counts_by_window[name] = dict(labels)
    require(
        sum(sum(x.values()) for x in counts_by_window.values()) == len(rows) == 62,
        "unmapped sources",
    )
    ext = load("t893/registry.json")["external"]["panels"]["all"]
    records = load("t893d/panel.json")
    model = load("t893c/equivalent.json")["summary"]
    bench = load("t893b/summary.json")["initial"]
    return {
        "t71_prior_labels": counts_by_window,
        "t893_registered_tickets": {k: v["tickets"] for k, v in ext.items()},
        "t893d_inputs": {
            m["family"]: m["requirement"] for m in records["eligible_inputs"]
        },
        "t893d_multi_site": records["multi_location_tasks"],
        "t893c_final_evidence_and_cited_endings": {
            k: [m["F"], m["Y"]] for k, m in model.items() if k.endswith(("-B", "-C"))
        },
        "t893b_old_fixed_plan_ms": {
            k: {
                p: round(bench[k]["with_cert_ms"][p], 2)
                for p in ("replay", "row", "group")
            }
            for k in ("retail", "beans", "sites")
        },
    }


def verify(decision, wrong):
    require(decision.allowed == (not wrong), "wrong decision")
    require(
        (decision.key is None if decision.allowed else decision.key in wrong),
        "false witness",
    )
    return "approved" if decision.allowed else "rejected_with_key"


def two_keys():
    totals = Counter()
    categories = Counter()
    signatures = set()
    with connect() as db:
        t75_join.materialize(db)
        for t in ("x", "y", "p"):
            db.execute(f"CREATE TABLE b_{t} AS SELECT 2*w+k AS id FROM {t}")
        db.execute("CREATE TABLE roster AS SELECT id FROM b_p")
        schema = t81.catalog(db)

        def bind(op, bg):
            return t81.compile_report(
                f"""SELECT p.id FROM b_p p
                {NAMES[op]} JOIN b_x x ON x.id=p.id
                {NAMES[bg]} JOIN b_y y ON y.id=p.id""",
                schema,
                "roster",
            )

        for bg in ("I", "L"):
            direct = {op: t75_join.replay(db, op, bg) for op in NAMES}
            plans = {op: bind(op, bg) for op in NAMES}
            facts = {op: acquire(db, plans[op], fixture_width=2) for op in NAMES}
            for old, new in t75_join.CHANGES:
                edit = plans[old].match(plans[new])
                for world in range(256):
                    want = direct[new][str(world)]
                    bad = {2 * world + i for i, n in enumerate(want) if n != 1}
                    receipt = decide(plans[old], facts[old][world], edit)
                    verify(screen(plans[old], facts[old][world])[edit], bad)
                    totals[verify(receipt, bad)] += 1
                    if old == "I":
                        evidence = facts[old][world]
                        signatures.add(
                            tuple(evidence[0, k] is not None for k in ("zero", "many"))
                        )
            if bg == "I":
                # Same 256 fixtures. Check both possible edit locations independently.
                for w in range(256):
                    report = plans["I"]
                    obs = facts["I"][w]
                    summarized = screen(report, obs)
                    old_counts = direct["I"][str(w)]
                    feasible = set()
                    for col, op in product((0, 1), ("L", "E")):
                        # Reverse x and y in the direct T7.5 oracle for position 1.
                        swap = (w % 16) * 16 + w // 16
                        want = direct[op][str(w if col == 0 else swap)]
                        bad = {2 * w + i for i, n in enumerate(want) if n != 1}
                        result = summarized[f"{col}:I>{op}"]
                        verify(result, bad)
                        if result.allowed:
                            feasible.add((col, op))
                    if old_counts == (1, 1):
                        categories["original_ok"] += 1
                    elif not feasible:
                        categories["no_passing_single_change"] += 1
                    else:
                        require(
                            len(feasible) == 1,
                            "ambiguous single fix on two INNER joins",
                        )
                        _, mode = next(iter(feasible))
                        require(
                            all(n <= 1 for n in old_counts)
                            if mode == "L"
                            else all(n >= 1 for n in old_counts),
                            "wrong edit family",
                        )
                        categories["only_inner_to_" + NAMES[mode].lower()] += 1
    require(
        len(signatures) == 4 and totals.total() == 2048 and categories.total() == 256,
        "incomplete grid",
    )
    return {
        "checks": totals.total(),
        "outcomes": dict(totals),
        "local_signatures": len(signatures),
        "two_inner_same_worlds": dict(categories),
    }


def boundaries():
    # Each of the first 100 T8.9.1 rows is its own one-key fixture.
    rows = [
        (i, x, y, t)
        for i, (x, y, t) in enumerate(product(MULT, MULT, (-1, 0, 1, None)), 1)
    ]
    totals = Counter()
    with connect() as db:
        install(db, rows, nkeys=len(rows))
        schema = t81.catalog(db)
        for bg in JOINS:
            for before, after in ((">", ">="), (">=", ">"), ("<", "<="), ("<=", "<")):
                r = t81.compile_report(render("INNER", bg, before), schema, "roster")
                edit = f"2:{TAGS[before]}>{TAGS[after]}"
                facts = acquire(db, r, fixture_width=1)
                actual = counts(db, render("INNER", bg, after))
                for key, *_ in rows:
                    wrong = {key} if actual[key] != 1 else set()
                    verify(screen(r, facts[key])[edit], wrong)
                    totals[verify(decide(r, facts[key], edit), wrong)] += 1
    require(totals.total() == 1200, "missing boundary state")
    return {"checks": totals.total(), "outcomes": dict(totals)}


def development():
    records = {}
    for c in cases():
        with connect() as db:
            db.execute(c["setup"])
            schema = t81.catalog(db)

            q = t81.compile_report(c["sql"], schema, c["roster"], c["views"])
            obs = acquire(db, q)
            outcomes = {}
            roster = counts(db, "SELECT * FROM " + c["roster"])
            for views, text in independent_variants(c["views"], c["sql"]):
                key = q.match(t81.compile_report(text, schema, c["roster"], views))
                actual = counts(db, inline(views, text))
                wrong = {
                    k for k in roster.keys() | actual.keys() if actual[k] != roster[k]
                }
                require(key not in outcomes, "duplicate manual edit")
                if obs is None:
                    outcomes[key] = {
                        "path": "replay_only",
                        "replay_bad_keys": sorted(wrong),
                    }
                else:
                    verify(screen(q, obs[0])[key], wrong)
                    answer = decide(q, obs[0], key)
                    outcomes[key] = {"path": verify(answer, wrong), "key": answer.key}
            require(set(outcomes) == set(q.candidates), "missing edit")
            records[c["name"]] = outcomes
    require(
        sum(map(len, records.values())) == 17 and len(records) == 6, "development set"
    )
    return records


def counterexamples():
    # Every relation below is a small hand-specified countermodel, evaluated by SQL.
    with connect() as db:
        db.execute("""CREATE TABLE roster AS SELECT 1 AS k;
            CREATE TABLE p AS SELECT 1 AS k;
            CREATE TABLE x(k INTEGER); CREATE TABLE y(k INTEGER);""")

        def switches():
            return [
                db.execute(f"""SELECT count(*) FROM p {op} JOIN x ON x.k=p.k
                 INNER JOIN y ON y.k=p.k""").fetchone()[0]
                for op in ("INNER", "LEFT")
            ]

        rows = []
        for n in range(4):
            if n:
                db.execute("INSERT INTO y VALUES (1)")
            rows.append(switches())
        require(
            rows == [[0, 0], [0, 1], [0, 2], [0, 3]],
            "local restoration or hidden copies",
        )
        db.execute("INSERT INTO x VALUES (1)")
        require(switches() == [3, 3], "switch cannot repair an existing multiple")
        # A dependent branch may remove all but one matching pair.
        db.execute("""CREATE TABLE a(k INTEGER, link INTEGER);
                   INSERT INTO a VALUES (1,11),(1,12);
                   CREATE TABLE b(link INTEGER); INSERT INTO b VALUES (11)""")
        sql = "SELECT p.k FROM p INNER JOIN a ON p.k=a.k INNER JOIN b ON a.link=b.link"
        require(counts(db, sql) == {1: 1}, "dependent counterexample")
        try:
            t81.compile_report(sql, t81.catalog(db), "roster")
        except ValueError:
            pass
        else:
            raise AssertionError("accepted dependent branch")
        # Every key can have a different bad branch. A fix at one site leaves the other.
        db.execute("""INSERT INTO roster VALUES (2); INSERT INTO p VALUES (2);
                DELETE FROM y; INSERT INTO y VALUES (2)""")
        require(switches() == [0, 1], "partial fix")
        q = t81.compile_report(
            "SELECT p.k FROM p INNER JOIN x ON p.k=x.k INNER JOIN y ON p.k=y.k",
            t81.catalog(db),
            "roster",
        )
        obs = acquire(db, q)[0]
        for i, o in product((0, 1), ("L", "E")):
            result = decide(q, obs, f"{i}:I>{o}")
            require(
                not result.allowed and result.key in (1, 2), "partial repair approved"
            )
        return {
            "matched_y_0_1_2_3_before_after_x_left": rows,
            "dependent_join_rejected": True,
            "two_different_failed_sites": "no single repair",
        }


def main():
    stamp = (BASE / "t893e/design.sha256").read_text().split()[0]
    require(
        stamp == sha256((ROOT / "studies/t893e_design.md").read_bytes()).hexdigest(),
        "design mismatch",
    )
    require(duckdb.__version__ == "1.4.3", "engine")
    emit(
        {
            "scope": "T8.9.3e offline semantics only",
            "design_sha256": stamp,
            "historical": published(),
            "two_keys": two_keys(),
            "boundary": boundaries(),
            "t81": development(),
            "counterexamples": counterexamples(),
            "official_runs": 0,
            "timing_claim": False,
        }
    )


if __name__ == "__main__":
    main()
