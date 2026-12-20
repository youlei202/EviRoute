"""Independent per-key SQL replay and a fixed set of non-blind development inputs."""

from hashlib import sha256

from t73_catalog import emit, require
from t73_replay import quote
from t893b import PLANS
from t893b_inputs import (
    ALL,
    WAREHOUSE,
    assert_keys,
    check_types,
    dataset,
    perturbed,
    variants,
)


def independent(db, task, n):
    """Full ledger including zeroes. No matching formula or inferred monotonicity."""
    keys = ",".join(map(quote, task.keys))
    versions = variants(task.text)
    base = f"SELECT {keys},-1 AS i FROM {quote(task.roster)}"
    rows = [base] + [
        f"SELECT {keys},{i} AS i FROM ({q}) v" for i, q in enumerate(versions)
    ]
    fields = [f"count(*) FILTER(WHERE i={i}) AS m{i}" for i in range(len(versions))]
    db.execute(f"""CREATE OR REPLACE TEMP TABLE ref_ledger AS SELECT {keys},
         count(*) FILTER(WHERE i=-1) AS expected,{",".join(fields)}
         FROM ({" UNION ALL ".join(rows)}) a GROUP BY {keys}""")
    require(
        db.execute("SELECT count(*),min(expected) FROM ref_ledger").fetchone()
        == (n, 1 if n else None),
        "outside roster",
    )
    terms = []
    for i in range(len(versions)):
        for metric in ("after", "resolved", "retained", "introduced"):
            for sign in (1, -1):
                old = f"greatest(({sign})*(expected-m0),0)"
                new = f"greatest(({sign})*(expected-m{i}),0)"
                expr = {
                    "after": new,
                    "resolved": f"greatest({old}-{new},0)",
                    "retained": f"least({old},{new})",
                    "introduced": f"greatest({new}-{old},0)",
                }[metric]
                terms.append(f"coalesce(sum({expr}),0)")
    result = db.execute("SELECT " + ",".join(terms) + " FROM ref_ledger").fetchone()
    out = []
    for i in range(len(versions)):
        r = result[8 * i : 8 * i + 8]
        out.append(
            {
                "after": list(r[:2]),
                "pass": r[:2] == (0, 0),
                "resolved": list(r[2:4]),
                "retained": list(r[4:6]),
                "introduced": list(r[6:]),
            }
        )
    return out


def verify(db, task, n, controls=False):
    a = task.compile()
    types = check_types(db, a)
    oracle = independent(db, task, n)
    require(
        len(oracle) == len(a.labels) == len(set(a.labels)),
        "candidate inventory mismatch",
    )
    for group in (False, True):
        on = " AND ".join(f"r.{quote(k)}=h.b{i}" for i, k in enumerate(task.keys))
        cond = " AND ".join(f"r.m{j}=h.m{j}" for j in a.plans)
        # Require exactly one match for each expected key, including vanished rows.
        stats = db.execute(f"""SELECT count(*),count(*) FILTER (WHERE r.expected=1 AND h.b0 IS NOT NULL AND {cond})
          FROM ref_ledger r FULL OUTER JOIN ({a.counts(group, True)}) h ON {on}""").fetchone()
        require(stats == (n, n), "per-key replay mismatch")
    reference = dict(zip(a.labels, oracle, strict=True))
    for plan in PLANS:
        require(a.execute(db, plan, n) == reference, "audit totals differ")
    db.execute("DROP TABLE ref_ledger")
    probes = ",".join(map(quote, a.probes))
    groups = db.execute(
        f"SELECT count(*) FROM (SELECT DISTINCT {probes} FROM {quote(a.source)})"
    ).fetchone()[0]
    return {
        "request_sha256": sha256(task.text.encode()).hexdigest(),
        "rows": n,
        "probes": a.probes,
        "types": types,
        "groups": groups,
        "controlled_input_change": controls,
        "receipt": reference,
        "feasible": [k for k, v in list(reference.items())[1:] if v["pass"]],
        "counts_verified": n * len(reference),
        "checked_plans": list(PLANS),
    }


def run():
    results = {}
    for kind in ALL:
        with dataset(kind) as (db, tasks, meta):
            orig = next(iter(tasks.values()))
            assert_keys(db, orig.text, meta["published"] or orig.roster, orig.keys)
            assert_keys(db, orig.text, orig.roster, orig.keys)
            for key, task in tasks.items():
                results[key] = verify(db, task, meta["n"])
            if kind in WAREHOUSE:
                for key, task in perturbed(db, orig):
                    results[kind + "." + key] = verify(db, task, meta["n"], True)
    return results


if __name__ == "__main__":
    emit(run())
