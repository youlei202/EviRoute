"""Decision-only branch witnesses on trusted T8.1 development snapshots.

No changes to a frozen tool. Never infer a business requirement from a query.
A populated slot carries a violating key, not an assertion that the final row
is missing rather than duplicated. These slots cannot answer an exact audit.
"""

from dataclasses import dataclass

from t73_catalog import require
from t81 import OPS, OPTIONS, quoted

# A new I/L/E choice on the same join retains the same right relation and ON.
FAILS = {"I": ("zero", "many"), "E": ("zero",), "L": ("many",)}


def aligned(db, report):
    """Test the physical precondition, separately from the declared contract."""
    base = f"SELECT {quoted(report.key)} k FROM {quoted(report.base)}"
    roster = f"SELECT {quoted(report.output)} k FROM {quoted(report.roster)}"
    return db.execute(f"""
        SELECT (SELECT count(*)=count(DISTINCT k) FROM ({roster}) r)
           AND NOT EXISTS ({base} EXCEPT ALL {roster})
           AND NOT EXISTS ({roster} EXCEPT ALL {base})""").fetchone()[0]


def _observations(report, bucket_size):
    # Bucket is used ONLY to vectorize independent fixtures in the check script.
    raw = [f"a.{quoted(report.key)} AS k"]
    columns = {}
    for i, f in enumerate(report.factors):
        modes = (f.op, *OPTIONS.get(f.op, ()))
        if f.op in FAILS:
            raw.append(f"{f.expression(f.op)} AS n{i}")
            for kind, test in (("zero", "=0"), ("many", ">1")):
                if any(kind in FAILS[op] for op in modes):
                    columns[i, kind] = f"n{i}{test}"
        else:
            require(f.op in OPS, "unsupported predicate")
            for op in modes:
                field = f"passes{i}_{op}"
                raw.append(f"({f.lhs} {OPS[op]} {f.rhs}) AS {field}")
                columns[i, op] = f"{field} IS NOT TRUE"
    group = "0" if bucket_size is None else f"k // {bucket_size}"
    outputs = [group + " AS world"]
    outputs.extend(
        f"min(k) FILTER(WHERE {cond}) AS w{i}_{kind}"
        for (i, kind), cond in columns.items()
    )
    query = f"SELECT {', '.join(outputs)} FROM (SELECT {', '.join(raw)} FROM {quoted(report.base)} a) u"
    if bucket_size is not None:
        query += " GROUP BY 1 ORDER BY 1"
    elif not columns:
        query = "SELECT 0 AS world"
    return query, tuple(columns)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    key: int | None


def first_violation(observations, i, op):
    for kind in FAILS.get(op, (op,)):
        key = observations[i, kind]
        if key is not None:
            return key
    return None


def screen(report, observations):
    """Boolean release plus a witness per single change, NOT an explore receipt.

    A change touches one factor, so two bad positions suffice to select an
    untouched violation. Only the edited position can need a new witness.
    """
    failed = []
    for i, f in enumerate(report.factors):
        key = first_violation(observations, i, f.op)
        if key is not None:
            failed.append((i, key))
            if len(failed) == 2:
                break
    out = {}
    for edit in report.candidates:
        pos, change = edit.split(":")
        index = int(pos)
        key = next((key for i, key in failed if i != index), None)
        if key is None:
            key = first_violation(observations, index, change.split(">")[1])
        out[edit] = Decision(key is None, key)
    return out


def decide(report, observations, edit="same"):
    """No cross-branch count products or per-version replay."""
    for i, f in enumerate(report.edited(edit)):
        key = first_violation(observations, i, f.op)
        if key is not None:
            return Decision(False, key)
    return Decision(True, None)


def acquire(db, report, *, fixture_width=None):
    """Caller supplies a T8.1-bound report in a single immutable snapshot.

    None signals an inapplicable method. No result on the report may be
    inferred in that case. The caller can separately replay a valid proposal.
    """
    if not aligned(db, report):
        return None
    if fixture_width is not None:
        require(
            type(fixture_width) is int and fixture_width > 0, "invalid fixture width"
        )
    query, columns = _observations(report, fixture_width)
    rows = db.execute(query).fetchall()
    require(
        fixture_width is not None or (len(rows) == 1 and rows[0][0] == 0),
        "missing evidence",
    )
    return {world: dict(zip(columns, values, strict=True)) for world, *values in rows}
