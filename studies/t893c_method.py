"""v1.1-rc fixed-request exploration on a trusted, immutable public snapshot.

An investigator may identify only the visible report and its roster contract.
The host binds the reviewed SQL and chooses the experimental arm. Only rows
are a tool observation. SQL, labels, counters and the full receipt stay with
the host to allow replay. No access to a task registry or grading function.

Scope: binary equality on like-typed keys, one row per upstream business key,
a single block of independent joins and deterministic input CTEs. The caller
prepares only authorized relations. This module is not an arbitrary SQL API.
"""

import duckdb
from sqlglot import exp
from sqlglot.errors import SqlglotError
from t73_catalog import require
from t893b import attest, compile_audit, table
from t893b_inputs import check_types

VERSION = "eviroute-1.1-rc"
_PLANS = {"C": "row", "D": "group"}


class Unsupported(ValueError):
    """An unsuccessful request still carries its attempted DB accesses."""

    def __init__(self, reason, accesses=None):
        super().__init__(reason)
        self.accesses = dict(accesses) if accesses is not None else _counts()


def _counts():
    return {"certification": 0, "metadata": 0, "evidence": 0}


class _Meter:
    """Count actual execute calls, including rejected or failed statements."""

    def __init__(self, db):
        self.db = db
        self.accesses = _counts()
        self.stage = "metadata"
        self.query = None

    def execute(self, statement):
        self.accesses[self.stage] += 1
        if self.stage == "evidence":
            self.query = statement
        return self.db.execute(statement)


def _scope(audit):
    # Do not silently omit an additional join block from the candidate list.
    root = audit.root
    require(
        len(list(root.find_all(exp.Join))) == len(audit.branches),
        "more than one join block",
    )
    for rel in root.find_all(exp.Table):
        table(rel)
    require(
        not root.find(
            exp.Limit, exp.Offset, exp.TableSample, exp.Collate, exp.Subquery
        ),
        "unverified source semantics",
    )
    for expr in root.find_all(exp.Func):
        require(
            isinstance(
                expr,
                (
                    exp.Case,
                    exp.If,
                    exp.Coalesce,
                    exp.Count,
                    exp.Sum,
                    exp.Min,
                    exp.Max,
                    exp.Avg,
                ),
            ),
            "unverified source function",
        )


def run(db, text, roster, keys, arm):
    """Evaluate the current report and each single INNER/LEFT switch in SQL order.

    'rows' contains [variant, missing, extra]. Slot zero is the current report.
    The same certification, type checks, enumeration and decoder serve both arms.
    """
    meter = _Meter(db)
    try:
        require(type(arm) is str and arm in _PLANS, "expected C or D")
        require(type(text) is str and text.strip(), "missing public SQL")
        require(type(keys) in (list, tuple) and keys, "expected an ordered roster key")
        plan = _PLANS[arm]
        audit = compile_audit(text, roster, keys)
        _scope(audit)
        meter.execute("DESCRIBE " + text)
        check_types(meter, audit)
        meter.stage = "certification"
        size = attest(meter, audit.source, audit.keys)
        meter.stage = "evidence"
        receipt = audit.execute(meter, plan, size)
        labels = audit.labels
        rows = [[i, *receipt[label]["after"]] for i, label in enumerate(labels)]
        return {
            "rows": rows,
            "sql": meter.query,
            "receipt": receipt,
            "plan": plan,
            "labels": labels,
            "size": size,
            "accesses": meter.accesses,
        }
    except (duckdb.Error, SqlglotError) as exc:
        # A binder diagnostic can contain data or otherwise invisible relation names.
        raise Unsupported(type(exc).__name__, meter.accesses) from None
    except ValueError as exc:
        raise Unsupported(str(exc), meter.accesses) from None


def explore(db, request, *, target, text, roster, keys, arm):
    """Bind an exact public selection to host-owned SQL and a fixed arm."""
    if (
        type(target) is not str
        or not target
        or type(keys) not in (tuple, list)
        or type(request) is not dict
        or request != {"target": target, "roster": roster, "keys": list(keys)}
    ):
        raise Unsupported("expected the visible target and roster contract")
    return run(db, text, roster, keys, arm)
