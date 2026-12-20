"""Two supplementary plans on the original T8.10.0 fragment. No data or scores."""
from t73_catalog import require
from t81 import quoted
from t810_plans import execute as original
from t893b_inputs import check_types

ADDED = ("shared_cte", "shared_outer")
PLANS = ("replay", "preagg", "row", *ADDED)


def _with(ctes):
    return "WITH " + ",\n".join(ctes) + "\n" if ctes else ""


def _key_columns(a):
    return ", ".join(f"s.{quoted(k)} AS b{i}" for i, k in enumerate(a.keys))


def shared_cte(a, *, detail=False):
    """Materialize one row of counts per roster row, then scan once per version."""
    name = "__rq_shared_counts"
    occupied = {a.source, *(b.relation for b in a.branches),
                *(cte.alias.lower() for cte in a.root.ctes)}
    while name in occupied:
        name += "_"
    cols = [_key_columns(a)] if detail else []
    joins = []
    for i, b in enumerate(a.branches):
        cols.append(f"r{i}.n AS n{i}")
        joins.append(f"""LEFT JOIN (
            SELECT {quoted(b.column)} AS v, count(*) AS n
            FROM {quoted(b.relation)} GROUP BY 1
        ) r{i} ON s.{quoted(b.probe)} = r{i}.v""")
    src = f"SELECT {', '.join(cols)} FROM {quoted(a.source)} s " + "\n".join(joins)
    prefix = _with([*a.ctes, f"{name} AS MATERIALIZED ({src})"])
    versions = []
    for j in a.plans:
        factors = []
        for i, b in enumerate(a.branches):
            keep_zero = b.left != (j == i + 1)
            factors.append(f"coalesce(n{i},{int(keep_zero)})")
        product = " * ".join(factors)
        if detail:
            keys = ", ".join(f"b{i}" for i in range(len(a.keys)))
            versions.append(f"SELECT {j} AS candidate, {keys}, {product} AS m FROM {name}")
        else:
            versions.append(f"""SELECT {j} AS candidate,
                coalesce(sum(if(m=0,1,0)),0) AS missing,
                coalesce(sum(greatest(m-1,0)),0) AS extra
            FROM (SELECT {product} AS m FROM {name}) v""")
    return prefix + "\nUNION ALL\n".join(versions)


def shared_outer(a, n, *, detail=False):
    """Expand one left-join tree. Each candidate drops its inner branches' padding."""
    joins = []
    for i, b in enumerate(a.branches):
        joins.append(f"""LEFT JOIN (
            SELECT {quoted(b.column)} AS v, TRUE AS hit FROM {quoted(b.relation)}
        ) r{i} ON s.{quoted(b.probe)} = r{i}.v""")
    src = f"FROM {quoted(a.source)} s " + "\n".join(joins)
    keys = ", ".join(f"s.{quoted(k)}" for k in a.keys)
    fields, totals = [], []
    for j in a.plans:
        required = [f"r{i}.hit" for i, b in enumerate(a.branches)
                    if (not b.left) != (j == i + 1)]
        cond = " FILTER (WHERE " + " AND ".join(required) + ")" if required else ""
        if detail:
            fields.append(f"count(*){cond} AS m{j}")
        else:
            fields += [f"count(*){cond} AS t{j}", f"count(DISTINCT ({keys})){cond} AS u{j}"]
            totals += [f"{n}-u{j} AS missing{j}", f"t{j}-u{j} AS extra{j}"]
    if detail:
        # Group the unfiltered bag so that a completely lost key still has m=0.
        return _with(a.ctes) + f"SELECT {_key_columns(a)}, {', '.join(fields)} {src} GROUP BY {keys}"
    inner = f"SELECT {', '.join(fields)} {src}"
    return _with(a.ctes) + f"SELECT {', '.join(totals)} FROM ({inner}) v"


def query(a, plan, n, *, detail=False):
    require(type(n) is int and n >= 0, "certified roster size required")
    require(plan in ADDED, "expected a supplementary plan")
    if plan == "shared_cte":
        return shared_cte(a, detail=detail)
    return shared_outer(a, n, detail=detail)


def execute(db, task, plan, n):
    """Use one attestation from the same snapshot. Keep all old paths unchanged."""
    require(plan in PLANS, "unregistered plan")
    if plan not in ADDED:
        return original(db, task, plan, n)
    a = task.compile()
    check_types(db, a)
    rows = db.execute(query(a, plan, n)).fetchall()
    if plan == "shared_cte":
        rows.sort()
        require([r[0] for r in rows] == list(a.plans), "incomplete materialized replay")
        pairs = [r[1:] for r in rows]
    else:
        require(len(rows) == 1 and len(rows[0]) == 2*len(a.plans), "incomplete outer rollup")
        pairs = list(zip(rows[0][::2], rows[0][1::2], strict=True))
    return a.receipt(pairs, n)
