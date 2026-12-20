"""T8.10.0. Fixed requests on the same attested public snapshots as T8.9.3b."""

from t73_catalog import require
from t81 import quoted
from t893b_inputs import check_types

PLANS = ("replay", "preagg", "row", "group")


def preaggregate(audit, *, detail=False):
    """One statement. Each version defines its own counts, with no optimizer hints."""
    prefix = "WITH " + ", ".join(audit.ctes) + " " if audit.ctes else ""
    keys = ", ".join(f"s.{quoted(k)} AS b{i}" for i, k in enumerate(audit.keys))
    joins = []
    for i, branch in enumerate(audit.branches):
        joins.append(f"""LEFT JOIN
            (SELECT {quoted(branch.column)} AS v, count(*) AS n
             FROM {quoted(branch.relation)} GROUP BY 1) r{i}
            ON s.{quoted(branch.probe)}=r{i}.v""")
    source = f"FROM {quoted(audit.source)} s " + " ".join(joins)
    versions = []
    for j in audit.plans:
        factors = []
        for i, branch in enumerate(audit.branches):
            left = not branch.left if j == i + 1 else branch.left
            factors.append(f"coalesce(r{i}.n,{int(left)})")
        multiplicity = " * ".join(factors)
        if detail:
            versions.append(
                f"SELECT {j} AS candidate,{keys},{multiplicity} AS m {source}"
            )
        else:
            versions.append(f"""SELECT {j} AS candidate,
                coalesce(sum(if(m=0,1,0)),0) AS missing,
                coalesce(sum(greatest(m-1,0)),0) AS extra
                FROM (SELECT {multiplicity} AS m {source}) v""")
    return prefix + " UNION ALL ".join(versions)


def execute(db, task, plan, n):
    """n comes from attest on this same immutable roster, never from expected results."""
    require(plan in PLANS, "unregistered plan")
    audit = task.compile()
    if plan != "replay":
        check_types(db, audit)
    if plan != "preagg":
        return audit.execute(db, plan, n)
    rows = sorted(db.execute(preaggregate(audit)).fetchall())
    require([r[0] for r in rows] == list(audit.plans), "incomplete preaggregation")
    return audit.receipt([tuple(r[1:]) for r in rows], n)
