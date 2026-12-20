"""Apply T8.2 only after T8.1 binds two independent joins on the roster key.

The trusted installer, never the model, supplies certified=True for exactly this
bound report and snapshot. It attests that P is the complete one-row-per-key,
non-null roster, key types agree, and receipt and optional publication are
authoritative for these branches in this order and for this version. Read no
business values to guess eligibility. A non-key join, extra filter, stale
artifact, or ambiguous mapping invalidates the shortcut. A mismatch against
full T8.1 replay on certified inputs would refute this bridge.

Unsupported is exclusively a pre-execution outcome. Runtime or evidence failures
must propagate to the caller's normal accounting and must not trigger free SQL.
"""

import re

import sqlglot as sg
from sqlglot import exp
from t81 import Report, quoted
from t82 import Answer, Request, Session, Snapshot


class Unsupported(ValueError):
    """An unverified precondition or an edit outside the two-branch fragment."""


def _check(condition, why):
    if not condition:
        raise Unsupported(why)


def _sources(report):
    _check(
        isinstance(report, Report) and len(report.factors) == 2, "two factors required"
    )
    tables = [report.base, report.roster, *(f.lhs for f in report.factors)]
    normalized = {quoted(t) for t in (*tables, "receipt", "publication")}
    _check(len(normalized) == 6, "overlapping sources or evidence names")
    root = "a." + quoted(report.key)
    sources = {"p": (report.base, report.key)}
    for side, factor in zip(("x", "y"), report.factors, strict=True):
        _check(factor.op == "I", "independent inner joins required")
        terms = factor.rhs.split(" = ")
        _check(
            len(terms) == 2 and terms.count(root) == 1, "must join on the roster key"
        )
        terms.remove(root)
        child = re.fullmatch(r'b\."([a-zA-Z_][a-zA-Z_0-9]*)"', terms[0])
        _check(child is not None, "unsupported predicate")
        sources[side] = (factor.lhs, child[1])
    return sources


def _rebind(sql, sources):
    """Map only the physical scans used by the trusted T8.2 template.

    External projections keep physical names out of the template's inner CTE
    scope, including when a real table is called prior or counts. The namespace
    __ev_ is reserved by the T8.1 binder. Rows and duplicates are preserved.
    """
    query = sg.parse_one(sql, read="duckdb")
    bindings = {}
    for table in query.find_all(exp.Table):
        role = table.name
        if role not in sources:
            continue
        physical, column = sources[role]
        placeholder = "__ev_" + role
        bindings[role] = (
            f"{placeholder} AS (SELECT {quoted(column)} AS k FROM {quoted(physical)})"
        )
        if not table.alias:
            table.set("alias", exp.TableAlias(this=exp.to_identifier(role)))
        table.set("this", exp.to_identifier(placeholder))
    if not bindings:
        return sql
    return "WITH " + ", ".join(bindings.values()) + " " + query.sql(dialect="duckdb")


class Bridge:
    """One T8.2 evidence cache per certified report and snapshot."""

    def __init__(self, report: Report, meta: Snapshot, execute, *, certified: bool):
        _check(certified is True, "uncertified roster or evidence")
        _check(
            isinstance(meta, Snapshot)
            and isinstance(meta.version, str)
            and meta.version.strip(),
            "missing snapshot identity",
        )
        _check(
            isinstance(meta.sizes, tuple)
            and len(meta.sizes) == 2
            and all(type(n) is int and n >= 0 for n in meta.sizes),
            "invalid branch estimates",
        )
        try:
            sources = _sources(report)

            def run(tag, sql):
                return execute(tag, _rebind(sql, sources))

            self._session = Session("online", meta, run)
        except ValueError as exc:
            raise Unsupported(str(exc)) from exc

    def ask(self, choice: str, goal: str) -> Answer:
        _check(choice in ("0:I>E", "1:I>E"), "expected one inner-to-existence edit")
        _check(goal in ("release", "audit"), "expected release or audit")
        side = "x" if choice == "0:I>E" else "y"
        return self._session.ask(Request(self._session.meta.version, side, goal))
