"""Controlled Q4-derived key membership workload. No agent and no timings."""

import json
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
from itertools import product

import duckdb

START = date(1993, 7, 1)
SCALES = ("0.01", "0.1", "1")
WINDOWS = (7, 92)


def query(end, omit, expand):
    where = f"o_orderdate {'>' if omit else '>='} DATE '{START}' AND o_orderdate < DATE '{end}'"
    match = "l_orderkey = o_orderkey AND l_commitdate < l_receiptdate"
    if expand:
        return f"SELECT o_orderkey FROM orders JOIN lineitem ON {match} WHERE {where}"
    return f"SELECT o_orderkey FROM orders WHERE {where} AND EXISTS (SELECT 1 FROM lineitem WHERE {match})"


def changed(reference, observed):
    return reference - observed, observed - reference


def describe(reference, original, revised):
    before, after = changed(reference, original), changed(reference, revised)
    out = {}
    for key, x, y in zip(("missing", "excess"), before, after, strict=True):
        out[key] = {
            "before": x.total(),
            "persistent": (x & y).total(),
            "cleared": (x - y).total(),
            "introduced": (y - x).total(),
            "after": y.total(),
        }
    out["compliant"] = revised == reference
    if out != pointwise(reference, original, revised):
        raise ValueError("directional discrepancy mismatch")
    return out


def pointwise(reference, original, revised):
    """Separate integer arithmetic, including keys absent on either side."""
    keys = set(reference) | set(original) | set(revised)
    out = {}
    for label, sign in (("missing", 1), ("excess", -1)):
        before = after = kept = fixed = introduced = 0
        for k in keys:
            x = max(0, sign * (reference[k] - original[k]))
            y = max(0, sign * (reference[k] - revised[k]))
            before += x
            after += y
            kept += min(x, y)
            fixed += max(0, x - y)
            introduced += max(0, y - x)
        out[label] = {
            "before": before,
            "after": after,
            "persistent": kept,
            "cleared": fixed,
            "introduced": introduced,
        }
    out["compliant"] = out["missing"]["after"] + out["excess"]["after"] == 0
    return out


def fingerprint(bag):
    return sha256(
        json.dumps(sorted(bag.items()), separators=(",", ":")).encode()
    ).hexdigest()


def window(db, days):
    end = START + timedelta(days=days)
    orders = dict(
        db.execute(
            "SELECT o_orderkey, o_orderdate FROM orders WHERE o_orderdate BETWEEN ? AND ?",
            [START, end],
        ).fetchall()
    )
    # Independent interpretation from raw dates and line items. No SQL join or EXISTS.
    tally = Counter()
    cursor = db.execute("SELECT l_orderkey, l_commitdate, l_receiptdate FROM lineitem")
    while block := cursor.fetchmany(50000):
        for order, commit, receipt in block:
            if order in orders and commit < receipt:
                tally[order] += 1
    reference = Counter({k: 1 for k in tally if orders[k] < end})
    bags = {}
    for omit, expand in product((False, True), repeat=2):
        gold = Counter(
            {
                k: n if expand else 1
                for k, n in tally.items()
                if START + timedelta(days=int(omit)) <= orders[k] < end
            }
        )
        actual = Counter(k for (k,) in db.execute(query(end, omit, expand)).fetchall())
        if actual != gold:
            raise ValueError("SQL disagrees with raw records")
        bags[omit, expand] = actual
    rows = []
    for (omit, expand), original in bags.items():
        for action, after in (
            ("include_first_day", (False, expand)),
            ("one_per_order", (omit, False)),
        ):
            revised = bags[after]
            rows.append(
                {
                    "omit": omit,
                    "expand": expand,
                    "action": action,
                    "observed_sha256": fingerprint(original),
                    "after_sha256": fingerprint(revised),
                    **describe(reference, original, revised),
                }
            )
    return {
        "days": days,
        "eligible": len(reference),
        "reference_sha256": fingerprint(reference),
        "eligible_fanout": dict(sorted(Counter(tally[k] for k in reference).items())),
        "checks": rows,
    }


def scale(sf):
    with duckdb.connect(config={"threads": 1}) as db:
        db.execute("LOAD tpch")
        db.execute(f"CALL dbgen(sf={sf})")
        tables = {
            t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in ("lineitem", "orders")
        }
        if (
            tables["orders"]
            != db.execute("SELECT count(distinct o_orderkey) FROM orders").fetchone()[0]
        ):
            raise ValueError("invalid order key")
        return {"sf": sf, **tables, "windows": [window(db, days) for days in WINDOWS]}


def report():
    if duckdb.__version__ != "1.4.3":
        raise ValueError("DuckDB 1.4.3 required")
    scales = [scale(sf) for sf in SCALES]
    rows = [x for s in scales for w in s["windows"] for x in w["checks"]]
    different = [x for x in rows if x["observed_sha256"] != x["after_sha256"]]
    return {
        "duckdb": duckdb.__version__,
        "family": "Q4 derived; order multiplicity",
        "start": START.isoformat(),
        "configurations": len(rows),
        "distinct_original_bags": len({x["observed_sha256"] for x in rows}),
        "changed_by_action": len(different),
        "changed_to_compliant": sum(x["compliant"] for x in different),
        "clean_controls": sum(not (x["omit"] or x["expand"]) for x in rows),
        "silent_mutations": sum(
            (x["omit"] or x["expand"])
            and not (x["missing"]["before"] or x["excess"]["before"])
            for x in rows
        ),
        "after_compliant": sum(x["compliant"] for x in rows),
        "after_introduced": sum(
            bool(x["missing"]["introduced"] or x["excess"]["introduced"]) for x in rows
        ),
        "scales": scales,
    }


if __name__ == "__main__":
    print(json.dumps(report(), sort_keys=True, indent=2))
