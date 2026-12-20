"""Synthetic, fixed-snapshot T8.2 controls, separate from planning and timing.

Every roster key should occur once. Two independent INNER joins yield the same
original output when X and Y swap roles. Replacing one by a SEMI join can clear
the duplicates only on the high-multiplicity side. The other side is complete,
missing at key 1, or duplicated at the last odd key. A first-key receipt can
expose the missing record, but cannot distinguish a clean batch from a distant
duplicate. Only the ready condition supplies the complete old publication.

Install uses SQL only. Verify separately compares direct joins with physical
branch counts and with the Python oracle. Neither function chooses a plan.
"""

from collections import Counter


def _require(test, message):
    if not test:
        raise ValueError(message)


def _validate(n, heavy, state):
    _require(type(n) is int and n >= 4 and n % 2 == 0, "expected an even roster")
    _require(heavy in ("x", "y"), "unknown high-multiplicity side")
    _require(state in ("near", "far", "clean"), "unknown state")


def _copies(k, n, heavy, state):
    large = 8 if k % 2 == 0 else 1
    small = 1 - int(state == "near" and k == 1) + int(state == "far" and k == n - 1)
    return (large, small) if heavy == "x" else (small, large)


def oracle(n, heavy, state):
    """Return both post-edit counts, including zeros, without reading DuckDB."""
    _validate(n, heavy, state)
    result = {"x": {}, "y": {}}
    for k in range(1, n + 1):
        x, y = _copies(k, n, heavy, state)
        result["x"][k] = y if x else 0
        result["y"][k] = x if y else 0
    return result


def install(db, n, heavy, state, access):
    """Install a single input into an empty connection, without validating it."""
    _validate(n, heavy, state)
    _require(access in ("ready", "rebuild", "absent"), "unknown access mode")
    db.execute("CREATE TABLE p(k INTEGER PRIMARY KEY)")
    db.execute(f"INSERT INTO p SELECT i FROM range(1, {n + 1}) keys(i)")
    for side in ("x", "y"):
        source = "SELECT k FROM p"
        if side == heavy:
            source += " UNION ALL SELECT k FROM p CROSS JOIN range(7) WHERE k % 2 = 0"
        elif state == "near":
            source += " WHERE k <> 1"
        elif state == "far":
            source += f" UNION ALL SELECT k FROM p WHERE k = {n - 1}"
        db.execute(f"CREATE TABLE {side} AS {source}")
    db.execute("""CREATE TABLE receipt AS SELECT 1::INTEGER AS k,
        (SELECT count(*) FROM x WHERE k = 1)::INTEGER AS xn,
        (SELECT count(*) FROM y WHERE k = 1)::INTEGER AS yn""")
    if access == "ready":
        db.execute("""CREATE TABLE publication AS
            WITH old AS (
                SELECT k, count(*) AS m FROM p INNER JOIN x USING(k)
                INNER JOIN y USING(k) GROUP BY k
            )
            SELECT k, coalesce(m, 0) AS m FROM p LEFT JOIN old USING(k)""")


def verify(db, n, heavy, state, access):
    """Check the fixture outside the measured runs. Raise on any disagreement."""
    answers = oracle(n, heavy, state)
    _require(access in ("ready", "rebuild", "absent"), "unknown access mode")

    def bag(source):
        return Counter(k for (k,) in db.execute("SELECT k FROM " + source).fetchall())

    keys = range(1, n + 1)
    _require(bag("p") == Counter(keys), "invalid roster")
    x, y = bag("x"), bag("y")
    large = n // 2 * 9
    small = n - int(state == "near") + int(state == "far")
    sizes = (large, small) if heavy == "x" else (small, large)
    _require((x.total(), y.total()) == sizes, "wrong branch sizes")
    _require(
        all((x[k], y[k]) == _copies(k, n, heavy, state) for k in keys),
        "wrong per-key multiplicities",
    )
    receipt = db.execute("SELECT k,xn,yn FROM receipt").fetchall()
    _require(receipt == [(1, x[1], y[1])], "wrong first-key receipt")
    old = bag("p INNER JOIN x USING(k) INNER JOIN y USING(k)")
    _require(all(old[k] == x[k] * y[k] for k in keys), "wrong old output")
    present = db.execute(
        "SELECT count(*) FROM duckdb_tables() WHERE table_name='publication'"
    ).fetchone()[0]
    _require(present == int(access == "ready"), "wrong publication visibility")
    if access == "ready":
        rows = db.execute("SELECT k,m FROM publication ORDER BY k").fetchall()
        _require(rows == [(k, old[k]) for k in keys], "wrong publication")
    for side, other in (("x", "y"), ("y", "x")):
        revised = bag(f"p SEMI JOIN {side} USING(k) INNER JOIN {other} USING(k)")
        _require(
            {k: revised[k] for k in keys} == answers[side],
            f"{side} SEMI join differs from oracle",
        )
