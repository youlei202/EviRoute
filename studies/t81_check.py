"""Independent replay of development records. No model, benchmark or timing."""

import re
from collections import Counter
from textwrap import dedent

import balance_other
import duckdb
import t75_join
from t73_catalog import emit, require
from t73_scale import describe
from t81 import catalog, compile_report
from t81_fixtures import cases


def connect():
    return duckdb.connect(config={"threads": 1, "enable_external_access": "false"})


def counts(db, sql):
    return Counter(k for (k,) in db.execute(sql).fetchall())


def validate(rows, *truth):
    require(len(rows) == len({row[0] for row in rows}), "duplicate key")
    require(
        set.union(*(set(c) for c in truth)) <= {row[0] for row in rows}, "missing key"
    )
    for key, *values in rows:
        require(values == [c[key] for c in truth], "incorrect key count")


def two_keys():
    """Keep the 256 worlds disjoint by a reversible physical key encoding."""
    with connect() as db:
        t75_join.materialize(db)
        for source in ("p", "x", "y"):
            db.execute(f"CREATE TABLE b_{source} AS SELECT 2*w+k AS id FROM {source}")
        db.execute("CREATE TABLE roster AS SELECT id FROM b_p")
        schema = catalog(db)
        facts = t75_join.fused_counts(db)
        operators = {"I": "INNER", "E": "SEMI", "L": "LEFT"}

        def bind(op, bg):
            return compile_report(
                f"""SELECT p.id FROM b_p p
                {operators[op]} JOIN b_x x ON x.id=p.id
                {operators[bg]} JOIN b_y y ON y.id=p.id""",
                schema,
                "roster",
            )

        total = Counter()
        for bg in ("I", "L"):
            expected = {k: t75_join.replay(db, k, bg) for k in operators}
            for change in t75_join.CHANGES:
                plan = bind(change[0], bg)
                all_rows = {r[0]: r[1:] for r in db.execute(plan.query()).fetchall()}
                chosen = plan.match(bind(change[1], bg))
                j = plan.candidates.index(chosen)
                given = db.execute(plan.query(chosen)).fetchall()
                require(len(given) == len(all_rows) == 512, "missing physical keys")
                by_key = {k: (r, m, v) for k, r, m, v in given}
                require(len(by_key) == 512, "duplicate key")
                for w in range(256):
                    answer = []
                    for i in range(2):
                        k = 2 * w + i
                        r, m, *cols = all_rows[k]
                        old = expected[change[0]][str(w)][i]
                        new = expected[change[1]][str(w)][i]
                        obs = facts[str(w)]
                        for op, count in zip(change, (old, new), strict=True):
                            require(
                                count
                                == t75_join.factor(op, obs["x", i])
                                * t75_join.factor(bg, obs["y", i]),
                                "fixed aggregate mismatch",
                            )
                        require(
                            (1, old, new) == (r, m, cols[j]) == by_key[k],
                            "specified or enumerated result differs",
                        )
                        answer.append(cols[j])
                    total["configurations"] += 1
                    total["release"] += int(answer == [1, 1])
        require(total["configurations"] == 2048, "lost configuration")
        return total


def independent_variants(views, sql):
    """Fixture-only textual edits. No ASTs or rewrite rules shared with the compiler."""
    pattern = r"\b(?:INNER JOIN|LEFT JOIN|scan_grade > 0)\b"
    for key, text in {**views, "": sql}.items():
        for hit in re.finditer(pattern, text):
            opts = {
                "INNER JOIN": ("SEMI JOIN", "LEFT JOIN"),
                "LEFT JOIN": ("INNER JOIN",),
                "scan_grade > 0": ("scan_grade >= 0",),
            }
            for replace in opts[hit.group()]:
                changed = text[: hit.start()] + replace + text[hit.end() :]
                yield ({**views, key: changed}, sql) if key else (views, changed)


def inline(views, sql):
    if not views:
        return sql
    return "WITH " + ", ".join(f"{k} AS ({v})" for k, v in views.items()) + " " + sql


def exercise(db, sql, views, roster, keep_rows):
    schema = catalog(db)

    def bind(text, definitions):
        return compile_report(text, schema, roster, definitions)

    # No edited text is presented at candidate generation time.
    report = bind(sql, views)
    combined = db.execute(report.query()).fetchall()
    expected = counts(db, "SELECT * FROM " + roster)
    old = counts(db, inline(views, sql))
    require(old == counts(db, report.replay()), "original lost lineage")
    truth = {}
    inactive = 0
    for edited_views, text in independent_variants(views, sql):
        actual = counts(db, inline(edited_views, text))
        choice = report.match(bind(text, edited_views))
        # This branch is present in the input files but not in the ancestry
        # of routed_returns. Check both mutations independently as no-ops.
        if edited_views.get("priced_returns") != views.get("priced_returns"):
            require(choice == "same" and actual == old, "inactive view affected output")
            inactive += 1
            continue
        require(choice not in truth, "edits collapsed")
        truth[choice] = actual
    require(set(truth) == set(report.candidates), "wrong set of edits")
    validate(combined, expected, old, *(truth[c] for c in report.candidates))
    results = {}
    for choice in report.candidates:
        new = truth[choice]
        require(new == counts(db, report.replay(choice)), "unfactored discrepancy")
        rows = db.execute(report.query(choice)).fetchall()
        validate(rows, expected, old, new)
        diffs = db.execute(report.query(choice, "differences")).fetchall()
        require(
            sorted(diffs) == sorted(r for r in rows if r[1] != r[2] or r[1] != r[3]),
            "missing differences",
        )
        witness = db.execute(report.query(choice, "witness")).fetchall()
        bad = sorted(r for r in rows if r[1] != r[3])
        require(witness == bad[:1], "wrong release witness")
        changes = describe(expected, old, new)
        results[choice] = {
            "compliant": changes["compliant"],
            "witness": witness,
            "missing": changes["missing"],
            "excess": changes["excess"],
        }
        if keep_rows:
            results[choice]["differences"] = sorted(diffs)
    require(
        inactive == (2 if "priced_returns" in views else 0), "lost inactive control"
    )
    return {
        "base": report.base,
        "physical_key": report.key,
        "candidates": results,
        "inactive_controls": inactive,
    }


def example():
    item = cases()[-1]
    with connect() as db:
        db.execute(item["setup"])
        report = compile_report(item["sql"], catalog(db), item["roster"], item["views"])
        return (
            "-- Synthetic shipment report. Run in an empty DuckDB database.\n"
            "-- Each expected shipment should appear exactly once.\n"
            + dedent(item["setup"]).strip()
            + "\n\n-- Original report\n"
            + item["sql"].replace("\n                  ", "\n")
            + ";\n\n-- Generated evidence query. Only rows with discrepancies are returned.\n"
            "-- after_0 keeps unapproved parcels, after_1 counts each approved parcel once\n"
            "-- before matching routes, after_2 requires an available route.\n"
            + report.query(goal="differences")
            + " ORDER BY k;\n"
        )


def report():
    require(duckdb.__version__ == "1.4.3", "DuckDB version")
    small = {}
    for c in cases():
        with connect() as db:
            db.execute(c["setup"])
            small[c["name"]] = exercise(db, c["sql"], c["views"], c["roster"], True)
    require(
        small["C"]["candidates"] == small["E"]["candidates"],
        "view decomposition changed answers",
    )
    returns = {}
    for case in balance_other.CASES:
        with connect() as db:
            balance_other.setup(db, case)
            db.execute("CREATE TABLE roster AS SELECT receipt_no FROM signed_book")
            returns[case] = exercise(
                db,
                "SELECT receipt_no FROM routed_returns",
                balance_other.initial()["files"],
                "roster",
                False,
            )
    return {
        "development_only": True,
        "two_keys": two_keys(),
        "fixtures": small,
        "returns": returns,
    }


if __name__ == "__main__":
    emit(report())
