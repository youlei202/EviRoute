"""Conditional evidence calculation on a pre-bound two-branch bag query.

No SQL recognition, business-key discovery, LLM, learned policy or timings.
I = inner join, L = left join, E = existence. Inputs are exact per-key
multiplicities, never estimates. The proof permits unbounded branch counts.
"""

from collections import Counter, defaultdict
from itertools import combinations, product

import duckdb
import t4_core
from t73_catalog import emit, require

CHANGES = ("IL", "LI", "IE", "EI")
SIDES = {"IL": "y", "LI": "x", "IE": "y", "EI": "x"}


def factor(op, count):
    require(type(count) is int and count >= 0, "invalid match count")
    return {"I": count, "L": max(1, count), "E": int(count > 0)}[op]


def plan(change, old, goal):
    """Return a fixed batch of exact match counts. No access to either source."""
    require(change in CHANGES and goal in ("counts", "release"), "outside fragment")
    require(
        old and all(type(m) is int and m >= 0 for m in old), "invalid original counts"
    )
    requests = []
    for index, m in enumerate(old):
        # Dropping all matches cannot convert a duplicated key to one row.
        if goal == "release" and (
            (m == 0 and change != "IL") or (m > 1 and change != "IE")
        ):
            return "refute", ()
        need = {"IL": m == 0, "LI": m > 0, "IE": m > 1, "EI": m > 0}[change]
        if need:
            requests.append((SIDES[change], index))
    return "evaluate", tuple(requests)


def decide(change, background, old, goal, replies):
    require(background in ("I", "L"), "unsupported background")
    status, requested = plan(change, old, goal)
    require(
        not (change == "LI" and background == "L" and 0 in old),
        "both left joins preserve the roster",
    )
    require(set(requested) == replies.keys(), "unexpected or missing observation")
    if status == "refute":
        return False
    out = list(old)
    for side, k in requested:
        n = replies[side, k]
        require(type(n) is int and n >= 0, "invalid count")
        if side == "y":
            g = factor(background, n)
            if old[k]:
                require(g > 0 and old[k] % g == 0, "incompatible multiplier")
            out[k] = g
        elif change == "LI":
            require(old[k] % max(1, n) == 0, "incompatible multiplier")
            out[k] = old[k] if n else 0
        else:
            require(n > 0, "existence contradicted")
            out[k] = old[k] * n
    return tuple(out) if goal == "counts" else all(n == 1 for n in out)


def materialize(db):
    """A separate two-key roster per scenario. A zero generates no child rows."""
    db.execute("""CREATE TABLE fixture AS
        SELECT a.i*64+b.i*16+c.i*4+d.i AS w, a.i AS x0,b.i AS x1,c.i AS y0,d.i AS y1
        FROM range(4) a(i), range(4) b(i), range(4) c(i), range(4) d(i)""")
    db.execute("create table p as select w,k from fixture, range(2) t(k)")
    for side in ("x", "y"):
        db.execute(f"""CREATE TABLE {side} AS
            SELECT w, 0 AS k FROM fixture, range({side}0) UNION ALL
            SELECT w, 1 AS k FROM fixture, range({side}1)""")
    rows = db.execute("select w,x0,x1,y0,y1 from fixture").fetchall()
    require(len(rows) == 256, "wrong domain size")
    return {
        str(w): {("x", 0): a, ("x", 1): b, ("y", 0): c, ("y", 1): d}
        for w, a, b, c, d in rows
    }


def replay(db, op, background):
    onx = "x.w=p.w AND x.k=p.k"
    left = {"I": "INNER", "L": "LEFT"}
    joinx = f"{left[op]} JOIN x ON {onx}" if op != "E" else ""
    guard = f"WHERE EXISTS(SELECT 1 FROM x WHERE {onx})" if op == "E" else ""
    # Directly execute the original bag semantics; no formula or derived counts.
    rows = db.execute(f"""SELECT p.w,p.k FROM p {joinx}
         {left[background]} JOIN y ON y.w=p.w AND y.k=p.k {guard}""").fetchall()
    freq = Counter(rows)
    return {str(w): (freq[w, 0], freq[w, 1]) for w in range(256)}


def fused_counts(db):
    """Strong fixed comparator, aggregate each child only once before joining."""
    records = db.execute("""SELECT p.w,p.k,coalesce(cx,0),coalesce(cy,0)
          FROM p LEFT JOIN (SELECT w,k,count(*) cx FROM x GROUP BY w,k) USING(w,k)
          LEFT JOIN (SELECT w,k,count(*) cy FROM y GROUP BY w,k) USING(w,k)""").fetchall()
    facts = defaultdict(dict)
    for w, k, x, y in records:
        facts[str(w)].update({("x", k): x, ("y", k): y})
    return dict(facts)


def measure(old, after, facts, change, background, goal):
    # At each original output evaluate all histories which produced it.
    grouped = defaultdict(list)
    for w, m in old.items():
        grouped[m].append(w)
    labels = {w: (v if goal == "counts" else v == (1, 1)) for w, v in after.items()}
    totals = Counter()
    for m, worlds in sorted(grouped.items()):
        _, request = plan(change, m, goal)
        universe = tuple(product(("x", "y"), range(2)))
        allowed = {w: {str(labels[w])} for w in worlds}
        tests = {str(q): {w: str(facts[w][q]) for w in worlds} for q in universe}
        best = t4_core.fixed(allowed, tests)["cost"]

        def sufficient(reads, worlds=worlds):
            seen = {}
            for w in worlds:
                t = tuple(facts[w][q] for q in reads)
                if seen.setdefault(t, labels[w]) != labels[w]:
                    return False
            return True

        brute = min(
            size
            for size in range(5)
            if any(sufficient(s) for s in combinations(universe, size))
        )
        require(brute == best and best <= len(request), "finite comparator mismatch")
        full = [q for q in universe if q[0] == SIDES[change]]
        require(sufficient(full), "one-side comparator invalid")
        anomalies = [q for q in universe if m[q[1]] != 1]
        for w in worlds:
            observed = {q: facts[w][q] for q in request}
            require(
                decide(change, background, m, goal, observed) == labels[w],
                "wrong answer",
            )
        n = len(worlds)
        totals.update(
            groups=1,
            trials=n,
            fixed_one_side_facts=n * len(full),
            planned_facts=n * len(request),
            finite_min_facts=n * best,
            strictly_above_finite_min=n * int(len(request) > best),
            no_additional_facts=n * int(not request),
            ambiguous_anomaly_only_groups=int(not sufficient(anomalies)),
        )
    return dict(totals)


def report():
    require(duckdb.__version__ == "1.4.3", "wrong DuckDB")
    by_change = {}
    sums = defaultdict(Counter)
    with duckdb.connect(config={"threads": 1, "enable_external_access": "false"}) as db:
        truth = materialize(db)
        facts = fused_counts(db)
        require(truth == facts, "one-shot counts inconsistent")
        for bg in ("I", "L"):
            outputs = {op: replay(db, op, bg) for op in ("I", "L", "E")}
            for op, values in outputs.items():
                for w, row in facts.items():
                    expected = tuple(
                        factor(op, row["x", i]) * factor(bg, row["y", i])
                        for i in range(2)
                    )
                    require(
                        expected == values[w], "fixed counts disagree with direct SQL"
                    )
            for change in CHANGES:
                cell = {}
                for goal in ("counts", "release"):
                    metrics = measure(
                        outputs[change[0]], outputs[change[1]], facts, change, bg, goal
                    )
                    cell[goal] = metrics
                    sums[goal].update(metrics)
                by_change[f"{change}_background_{bg}"] = cell
    return {
        "development_only": True,
        "prebound": True,
        "timing": False,
        "inputs": 256,
        "by_change": by_change,
        "totals": dict(sums),
    }


if __name__ == "__main__":
    emit(report())
