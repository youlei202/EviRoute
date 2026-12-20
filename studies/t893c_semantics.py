"""Offline counterexamples for A/B SQL, independent of the primary score.

Run only after collecting the public traces. The two deliberately changed
inputs test for coincidental numerical agreement. Passing both is not a proof
of SQL equivalence. No model service, saved answer or solver is consulted.
"""

from collections import Counter
from unittest.mock import patch

import duckdb
import sqlglot
import step4_readonly as guard
from t73_catalog import require
from t73_replay import quote
from t893b_check import independent
from t893b_inputs import ALL, dataset
from t893b_model import query
from t893c_score import _integer

# Actual physical inputs of the published SQL. Alter rows BEFORE filtering and
# aggregation. In particular, repeating an item/payment in Beans cannot create
# an extra output order under the two GROUP BYs.
_INPUTS = {
    "retail": (
        "invoice_date",
        (
            ("t73_dim_date", "date_day", "TRUE"),
            ("t73_fct_fx_rates_daily", "date_day", "currency_code='GBP'"),
            ("t73_fct_fx_rates_daily", "date_day", "currency_code='USD'"),
        ),
    ),
    "sites": (
        "country_iso3",
        (("t73_dim_grid_emission_factors", "country_iso3", "is_latest_available"),),
    ),
    "beans": (
        "order_id",
        (("stg_order_items", "order_id", "TRUE"), ("stg_payments", "order_id", "TRUE")),
    ),
}
_SNAPSHOTS = ("gaps", "mixed")


def _change(db, kind, task, name):
    """Mutate only the disposable in-memory copy owned by dataset()."""
    probe, rights = _INPUTS[kind]
    roster = quote(task.roster)
    common = [f"SELECT {probe} FROM {roster} WHERE {probe} IS NOT NULL"]
    common += [f"SELECT {k} FROM {table} WHERE {cond}" for table, k, cond in rights]
    direction = "ASC" if name == "gaps" else "DESC"
    keys = [
        k
        for (k,) in db.execute(
            " INTERSECT ".join(common) + f" ORDER BY 1 {direction} LIMIT 12"
        ).fetchall()
    ]
    require(len(keys) == 12, "insufficient matching public keys")
    if kind == "retail":
        # Keep all invoice lines on each sampled date, including repeated probes.
        db.execute(
            f"DELETE FROM {roster} WHERE {probe} NOT IN (SELECT unnest(?))", [keys]
        )
    # On the second input add one more gap per branch if there are several.
    # Also repeat one common key, and a key missing from the next branch.
    # This tests multiplicative and switch-dependent excess in retail, and
    # cancellation of missing and excess counts in the inner join for sites.
    widths = [
        i + int(name == "mixed" and len(rights) > 1) for i in range(1, len(rights) + 1)
    ]
    offset = 0
    for width, (table, k, cond) in zip(widths, rights, strict=True):
        db.execute(
            f"DELETE FROM {table} WHERE {cond} AND {k} IN (SELECT unnest(?))",
            [keys[offset : offset + width]],
        )
        offset += width
        if name == "mixed":
            copies = [keys[-1]]
            if len(rights) > 1:
                copies.append(keys[offset % sum(widths)])
            db.execute(
                f"INSERT INTO {table} SELECT * FROM {table} WHERE {cond} AND {k} IN (SELECT unnest(?))",
                [copies],
            )
    return db.execute(f"SELECT count(*) FROM {roster}").fetchone()[0]


def _compare(rows, expected):
    if len(rows) > 100:
        return {"status": "truncated"}
    if any(len(row) != 3 for row in rows):
        return {"status": "invalid"}
    try:
        triples = [list(map(_integer, row)) for row in rows]
    except (ValueError, ArithmeticError):
        return {"status": "invalid"}
    seen = Counter(row[0] for row in triples)
    duplicates = sorted(i for i, n in seen.items() if n != 1)
    ids = set(range(len(expected)))
    correct = {
        i for i, *pair in triples if i in ids and seen[i] == 1 and pair == expected[i]
    }
    wrong = seen.keys() - correct
    status = "exact" if correct == ids else "partial"
    if wrong or not seen:
        status = "wrong" if wrong else "empty"
    return {
        "status": status,
        "rows": triples,
        "correct": sorted(correct),
        "wrong": sorted(wrong),
        "missing": sorted(ids - seen.keys()),
        "duplicates": duplicates,
        "unexpected": sorted(seen.keys() - ids),
    }


def _check(db, tables, sql, expected):
    # The older one-shot helper strips Markdown fences. Multi-turn traces
    # contain raw SQL, so reject wrappers instead of changing the input.
    if not isinstance(sql, str) or sql.lstrip().startswith("```"):
        return {"status": "rejected"}
    db.execute("BEGIN TRANSACTION READ ONLY")
    try:
        rows = query(db, tables, sql)
    except duckdb.InterruptException:
        return {"status": "timeout"}
    except guard._Rejected:
        return {"status": "rejected"}
    except (
        duckdb.Error,
        sqlglot.errors.SqlglotError,
        ValueError,
        OverflowError,
        RecursionError,
    ) as exc:
        return {"status": "sql_error", "error": type(exc).__name__}
    finally:
        db.rollback()
    return _compare(rows, expected)


def _summary(checks):
    status = next(
        (r["status"] for r in checks if r["status"] not in ("exact", "partial")), None
    )
    covered = []
    if status is None:
        covered = sorted(set.intersection(*(set(r["correct"]) for r in checks)))
        status = "exact" if all(r["status"] == "exact" for r in checks) else "partial"
        if not covered:
            status = "inconsistent"
    return {
        "status": status,
        "exact": status == "exact",
        "covered": covered,
        "checks": checks,
    }


def audit(cases):
    """Map {case: {query_id: sql}} to identically keyed offline checks.

    A query may cover a subset of variant numbers. As in the primary score,
    no contradictory or duplicate reply can be cited, even if one row matches.
    'covered' only credits numbers correct on both changed inputs. Per-input
    expected pairs are ordered by variant number, starting with the current SQL.
    """
    results = {c: {q: [] for q in queries} for c, queries in cases.items()}
    require(all(c.partition(".")[0] in ALL for c in cases), "unknown public pipeline")
    with (
        patch.object(guard, "_NODES", guard._NODES | {"tuple", "struct"}),
        patch.object(guard, "_FUNCTIONS", guard._FUNCTIONS | {"row", "struct_pack"}),
    ):
        for kind in ALL:
            selected = [c for c in cases if c.startswith(kind + ".")]
            if not selected:
                continue
            for name in _SNAPSHOTS:
                with dataset(kind) as (db, tasks, meta):
                    require(set(selected) <= tasks.keys(), "unknown public position")
                    if meta["published"]:
                        db.execute("DROP TABLE " + quote(meta["published"]))
                    tables = {r[0] for r in db.execute("SHOW TABLES").fetchall()}
                    n = _change(db, kind, tasks[selected[0]], name)
                    for case in selected:
                        expected = [r["after"] for r in independent(db, tasks[case], n)]
                        db.execute("DROP TABLE ref_ledger")
                        for ident, sql in cases[case].items():
                            check = _check(db, tables, sql, expected)
                            results[case][ident].append(
                                {"snapshot": name, "expected": expected, **check}
                            )
    return {
        c: {q: _summary(checks) for q, checks in queries.items()}
        for c, queries in results.items()
    }
