"""Offline semantic checks, no agents, evaluator, holdout records or timing.

Fixture SQL is executed independently of the procedure being checked. Count
clipping below models information requirements, not a change to EviRoute.
"""

from collections import Counter
from itertools import product
from operator import ge, gt, le, lt

import duckdb
import t81
import t82
import t85
from t6_freeze_access import Book, wire_digest
from t6_freeze_values import ReadOnly
from t73_catalog import emit, require
from t81_check import connect, counts, independent_variants, inline
from t81_fixtures import cases
from t83 import Trial

MULT = (0, 1, 2, 3, 8)
TESTS = {">": gt, ">=": ge, "<": lt, "<=": le}
JOINS = ("INNER", "LEFT", "SEMI")
EDITS = (
    ("INNER", "LEFT"),
    ("LEFT", "INNER"),
    ("INNER", "SEMI"),
    ("SEMI", "INNER"),
    (">", ">="),
    (">=", ">"),
    ("<", "<="),
    ("<=", "<"),
)


def diff(a, b):
    return (a - b).total(), (b - a).total()


def bad(roster, observed):
    return {k for k in roster.keys() | observed.keys() if roster[k] != observed[k]}


def fixed_inputs():
    """A-F: pre-existing SQL and independently edited versions, with views."""
    result = {}
    for case in cases():
        with connect() as db:
            db.execute(case["setup"])
            src, views, roster = case["sql"], case["views"], case["roster"]
            schema = t81.catalog(db)
            report = t81.compile_report(src, schema, roster, views)
            original = counts(db, inline(views, src))
            expected = counts(db, "SELECT * FROM " + roster)
            keys = sorted(expected)
            before = [original[k] for k in keys]
            rows = db.execute(report.query()).fetchall()
            changes = {}
            for altered, text in independent_variants(views, src):
                label = report.match(t81.compile_report(text, schema, roster, altered))
                actual = counts(db, inline(altered, text))
                pos = report.candidates.index(label)
                require(
                    len(rows) == len(keys)
                    and {r[0] for r in rows} == set(keys)
                    and not (actual.keys() | original.keys()) - set(keys),
                    "wrong coverage",
                )
                require(
                    all(
                        (r[1], r[2], r[pos + 3])
                        == (expected[r[0]], original[r[0]], actual[r[0]])
                        for r in rows
                    ),
                    "bad fixture replay",
                )
                changes[label] = [actual[k] for k in keys]
            require(set(changes) == set(report.candidates), "missing edit")
            result[case["name"]] = {"keys": keys, "before": before, "after": changes}
    f = result["F"]
    require(
        f["before"] == [1, 0, 2, 2, 1] and f["after"]["0:I>L"] == [3, 1, 2, 2, 1],
        "new damage",
    )
    require(
        result["C"]["before"] == result["D"]["before"]
        and result["C"]["after"]["0:I>E"] == [1, 1]
        and result["D"]["after"]["0:I>E"] == [2, 1],
        "opposite outcomes",
    )
    return result


# Independent fixture builder. All keys share a synthetic batch, never an
# implicit assumption that different rows constitute different incidents.
def grid():
    lines = [
        (i, x, y, t)
        for i, (x, y, t) in enumerate(product(MULT, MULT, (-1, 0, 1, None)), 1)
    ]
    # Two distinct physical rows for key 101. 102 absent. Two unexpected keys.
    lines += [(101, 1, 1, 1), (101, 3, 1, 0), (103, 1, 1, -1), (None, 1, 1, 1)]
    return lines


def install(db, lines, nkeys=102):
    db.execute(
        "CREATE TABLE roster AS SELECT i::INTEGER k FROM range(1,?) t(i)", [nkeys + 1]
    )
    db.execute("""
       CREATE TABLE p(k INTEGER, i INTEGER, t INTEGER);
       CREATE TABLE x(i INTEGER); CREATE TABLE y(i INTEGER)""")
    db.executemany(
        "INSERT INTO p VALUES (?,?,?)",
        [(k, i, t) for i, (k, _, _, t) in enumerate(lines)],
    )
    for j, tab in enumerate(("x", "y"), 1):
        values = [(i,) for i, r in enumerate(lines) for _ in range(r[j])]
        if values:
            db.executemany("INSERT INTO " + tab + " VALUES (?)", values)


def query(op, bg):
    first, cond = (op, ">=") if op in JOINS else ("INNER", op)
    return render(first, bg, cond)


def render(first, bg, cond):
    return f"""SELECT p.k FROM p {first} JOIN x ON x.i=p.i
        {bg} JOIN y ON y.i=p.i WHERE p.t {cond} 0"""


def all_edits(db, roster, op, bg):
    """Independently change each of the two JOINs and the one comparison."""
    tags = {
        "INNER": "I",
        "SEMI": "E",
        "LEFT": "L",
        ">": "GT",
        ">=": "GTE",
        "<": "LT",
        "<=": "LTE",
    }
    parts = [op, bg, ">="] if op in JOINS else ["INNER", bg, op]
    out = {}
    for i, part in enumerate(parts):
        for a, b in EDITS:
            if a == part:
                edited = parts.copy()
                edited[i] = b
                actual = counts(db, render(*edited))
                missing, extra = diff(roster, actual)
                out[f"{i}:{tags[a]}>{tags[b]}"] = {"missing": missing, "extra": extra}
    return out


def model(lines, op, bg, clipped):
    """Recompute each version positively. Never subtract compressed values."""

    def bound(n):
        return min(2, n) if clipped else n

    def factor(join, n):
        n = bound(n)
        return {"INNER": n, "LEFT": max(1, n), "SEMI": int(n > 0)}[join]

    join, pred = (op, ge) if op in JOINS else ("INNER", TESTS[op])
    result = Counter()
    for k, x, y, t in lines:
        if t is not None and pred(t, 0):
            copies = bound(factor(join, x) * factor(bg, y))
            result[k] = bound(result[k] + copies)
    return result


def receipts(before, after, lines, nkeys=102):
    """Call the frozen check interface with public synthetic SQL only."""
    files = {"original.sql": before, "changed.sql": after}
    packet = {
        "files": files,
        "version": wire_digest(repr((files, lines, nkeys))),
        "output_schemas": {n: [["k", "INTEGER"]] for n in ("original", "changed")},
    }

    def setup(db):
        install(db, lines, nkeys)
        packet["catalog"] = t81.catalog(db)

    with ReadOnly(setup, len) as db:
        trial = t85.Investigation(Trial("C", db, Book(files, [len, len]), len, packet))
        return {
            goal: trial.check(
                {
                    "goal": goal,
                    "report": "original",
                    "proposal": None if goal == "explore" else "changed",
                    "roster": None if goal == "compare" else "roster",
                }
            )
            for goal in ("release", "audit", "explore", "compare")
        }


def crossing():
    lines = grid()
    results = []
    with connect() as db:
        install(db, lines)
        roster = counts(db, "SELECT k FROM roster")
        schema = t81.catalog(db)
        for (a, b), bg in product(EDITS, JOINS):
            before, after = query(a, bg), query(b, bg)
            orig, actual = counts(db, before), counts(db, after)
            for op, target in [(a, orig), (b, actual)]:
                exact = model(lines, op, bg, False)
                coarse = model(lines, op, bg, True)
                require(
                    exact == target
                    and coarse == Counter({k: min(2, v) for k, v in target.items()}),
                    f"count mismatch {op} {bg}",
                )
                require(
                    bad(roster, coarse) == bad(roster, target), "wrong violating keys"
                )
            report = t81.compile_report(before, schema, "roster")
            chosen = report.match(t81.compile_report(after, schema, "roster"))
            rows = db.execute(report.query(chosen)).fetchall()
            require(
                len(rows) == len({r[0] for r in rows})
                and {r[0] for r in rows} == set(roster) | {k for k, *_ in lines}
                and all(
                    tuple(r[1:]) == (roster[r[0]], orig[r[0]], actual[r[0]])
                    for r in rows
                ),
                "ledger differs from independent SQL",
            )
            answers = receipts(before, after, lines)
            missing, extra = diff(roster, actual)
            audit = {"missing": missing, "extra": extra}
            require(answers["audit"]["value"] == audit, "wrong totals")
            explore = answers["explore"]
            truth = all_edits(db, roster, a, bg)
            require(
                explore["value"] == truth
                and truth[chosen] == audit
                and set(explore["compliant"])
                == {k for k, v in truth.items() if not any(v.values())},
                "wrong candidate set, totals or decision",
            )
            release = answers["release"]["value"]
            violations = bad(roster, actual)
            require(
                release["allowed"] == (not violations)
                and (
                    release["key"] in violations
                    if violations
                    else release["key"] is None
                ),
                "unjustified release",
            )
            removed, added = diff(orig, actual)
            require(
                answers["compare"]["value"] == {"removed": removed, "added": added},
                "wrong version counts",
            )
            results.append(
                {
                    "edit": [a, b],
                    "background": bg,
                    "alternatives": len(truth),
                    "violations": len(violations),
                    "changed_keys": len(bad(orig, actual)),
                    "audit": audit,
                    "compare": {"removed": removed, "added": added},
                }
            )
    require(len(results) == 24, "incomplete matrix")
    return results


def one_change(lines, a="INNER", b="SEMI", nkeys=1):
    before, after = query(a, "INNER"), query(b, "INNER")
    with connect() as db:
        install(db, lines, nkeys)
        old, new = counts(db, before), counts(db, after)
        roster = counts(db, "SELECT k FROM roster")
        candidates = all_edits(db, roster, a, "INNER")
        require(
            model(lines, b, "INNER", True)
            == Counter({k: min(2, n) for k, n in new.items()}),
            "clipped small case",
        )
    answers = receipts(before, after, lines, nkeys)
    require(
        answers["explore"]["value"] == candidates
        and set(answers["explore"]["compliant"])
        == {k for k, v in candidates.items() if not any(v.values())},
        "wrong small-batch alternatives",
    )
    values = {k: v["value"] for k, v in answers.items() if k != "explore"}
    missing, extra = diff(roster, new)
    removed, added = diff(old, new)
    require(
        values["audit"] == {"missing": missing, "extra": extra}
        and values["compare"] == {"removed": removed, "added": added},
        "small counts",
    )
    wrong = bad(roster, new)
    require(
        values["release"]["allowed"] == (not wrong)
        and (
            values["release"]["key"] in wrong
            if wrong
            else values["release"]["key"] is None
        ),
        "small witness",
    )
    return dict(
        before=[old[k] for k in sorted(roster)],
        after=[new[k] for k in sorted(roster)],
        **values,
    )


def contrasts():
    eight = [
        dict(x=x, y=8 // x, **one_change([(1, x, 8 // x, 1)])) for x in (8, 4, 2, 1)
    ]
    require(
        all(
            e["before"] == [8]
            and e["after"] == [e["y"]]
            and e["release"]["allowed"] == (e["x"] == 8) == (e["y"] == 1)
            for e in eight
        ),
        "incorrect single-side prediction",
    )
    require(
        eight[1]["release"] == eight[2]["release"]
        and eight[1]["audit"] != eight[2]["audit"],
        "a witness need not determine the totals",
    )
    swap = [one_change([(1, 1, y, 1), (2, 1, 3 - y, 1)], nkeys=2) for y in (1, 2)]
    require(
        swap[0]["audit"] == swap[1]["audit"] == {"missing": 0, "extra": 1}
        and swap[0]["release"]["key"] != swap[1]["release"]["key"]
        and all(e["compare"] == {"removed": 0, "added": 0} for e in swap),
        "audit or equality does not identify a common witness",
    )
    grain = [one_change([(1, x, 1, 1), (1, 2 - x, 1, 1)]) for x in (2, 1)]
    require(
        grain[0]["before"] == grain[1]["before"] == [2]
        and [r["after"] for r in grain] == [[1], [2]],
        "division at wrong grain",
    )
    boundary = [
        dict(t=t, y=y, **one_change([(1, 1, y, t)], ">", ">="))
        for t, y in [(0, 0), (0, 1), (0, 2), (-1, 1), (None, 1)]
    ]
    require(
        all(r["before"] == [0] for r in boundary)
        and [r["after"][0] for r in boundary] == [0, 1, 2, 0, 0],
        "boundary visibility",
    )
    return {
        "eight": eight,
        "swapped_witness": swap,
        "wrong_grain": grain,
        "boundary": boundary,
    }


def alternative_paths():
    # Same restricted two-INNER-join setup as T8.2. Include zero products.
    domain = (*MULT, 4)
    lines = list(enumerate(product(domain, repeat=2), 1))
    with connect() as db:
        db.execute(
            "CREATE TABLE p(k INTEGER PRIMARY KEY); CREATE TABLE x(k INTEGER); CREATE TABLE y(k INTEGER)"
        )
        db.executemany("INSERT INTO p VALUES (?)", [(k,) for k, _ in lines])
        for j, tab in enumerate(("x", "y")):
            db.executemany(
                "INSERT INTO " + tab + " VALUES (?)",
                [(k,) for k, ns in lines for _ in range(ns[j])],
            )
        old = counts(db, "SELECT k FROM p INNER JOIN x USING(k) INNER JOIN y USING(k)")
        new = counts(db, "SELECT k FROM p SEMI JOIN x USING(k) INNER JOIN y USING(k)")
        xs = counts(db, "SELECT k FROM x")
        ys = counts(db, "SELECT k FROM y")
        db.execute("CREATE TABLE publication(k INTEGER, m INTEGER)")
        db.executemany(
            "INSERT INTO publication VALUES (?,?)", [(k, old[k]) for k, _ in lines]
        )
        direct = db.execute(t82.direct_sql("x", "audit")).fetchone()
        for side in (None, "x", "y"):
            require(
                db.execute(t82.joint_sql(side)).fetchone()[:3] == direct,
                "frozen T8.2 audit mismatch",
            )
        for k, _ in lines:
            m = old[k]
            x, y = xs[k], ys[k]
            if m:
                require(x > 0 and m % x == 0, "bad input")
            from_x = m // x if m else 0
            from_y = y if m else 0
            require(new[k] == from_x == from_y, "one side not sufficient")
            require(
                (new[k] == 1) == (m > 0 and x == m) == (m > 0 and y == 1),
                "one bit decision",
            )
    return {
        "pairs": len(lines),
        "old_zero": sum(not old[k] for k, _ in lines),
        "positive": len(old),
    }


if __name__ == "__main__":
    emit(
        {
            "version": t85.VERSION,
            "duckdb": duckdb.__version__,
            "fixtures": fixed_inputs(),
            "matrix": crossing(),
            "contrasts": contrasts(),
            "two_inner": alternative_paths(),
        }
    )
