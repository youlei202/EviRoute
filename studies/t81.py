"""One-change evidence compiler for a typed, same-snapshot DuckDB bag report.

Inputs are trusted snapshot metadata, SQL definitions and a declared membership
contract. No row values, proposed fault locations or evaluation labels are used
to bind the report. This is a restricted relational compiler, not a SQL sandbox.
"""

import re
from collections import Counter
from dataclasses import dataclass

import sqlglot as sg
from sqlglot import exp as e
from t73_catalog import require

# Only this finite set of counterfactuals has a defined interpretation.
OPTIONS = {
    "I": ("L", "E"),
    "L": ("I",),
    "E": ("I",),
    "GT": ("GTE",),
    "GTE": ("GT",),
    "LT": ("LTE",),
    "LTE": ("LT",),
}
OPS = {"GT": ">", "GTE": ">=", "LT": "<", "LTE": "<=", "EQ": "="}
INTEGERS = {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT"}


def name(s):
    require(
        isinstance(s, str)
        and re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", s)
        and not s.lower().startswith("__ev_"),
        "unsupported identifier",
    )
    return s.lower()


def quoted(s):
    return '"' + name(s) + '"'


def catalog(db):
    """Use physical columns only. The caller installs ordinary single-schema tables."""
    rows = db.execute("""SELECT c.table_name,c.column_name,c.data_type
        FROM information_schema.columns c JOIN information_schema.tables t
        USING (table_catalog,table_schema,table_name)
        WHERE t.table_type='BASE TABLE' AND c.table_schema='main'
        AND c.table_catalog=current_database() ORDER BY c.table_name,c.ordinal_position""").fetchall()
    schema = {}
    for table, column, kind in rows:
        schema.setdefault(table.lower(), {})[column.lower()] = kind
    return schema


@dataclass(frozen=True)
class Factor:
    # Equal signatures apart from op mean the operands, sources and scope agree.
    op: str
    lhs: str
    rhs: str

    def expression(self, op):
        if self.op in ("I", "L", "E"):
            return f"(SELECT count(*)::HUGEINT FROM {quoted(self.lhs)} AS b WHERE {self.rhs})"
        return f"if({self.lhs} {OPS[op]} {self.rhs},1,0)::HUGEINT"

    def weight(self, i, op):
        n = f"n{i}"
        if op == "I":
            return n
        if op == "L":
            return f"greatest(1,{n})"
        if op == "E":
            return f"if({n}>0,1,0)::HUGEINT"
        return n if op == self.op else f"alt{i}"


@dataclass(frozen=True)
class Report:
    base: str
    key: str
    roster: str
    output: str
    factors: tuple[Factor, ...]

    @property
    def candidates(self):
        return tuple(
            f"{i}:{f.op}>{op}"
            for i, f in enumerate(self.factors)
            for op in OPTIONS.get(f.op, ())
        )

    def match(self, other):
        """Validate a supplied proposal by structural comparison, including no-ops."""
        require(
            (self.base, self.key, self.roster, self.output)
            == (other.base, other.key, other.roster, other.output),
            "proposal changes scope",
        )
        # Changing JOIN to WHERE EXISTS moves that branch after the other
        # joins. Only the previously checked independent factors commute.
        after = Counter(other.factors)
        if Counter(self.factors) == after:
            return "same"
        choices = [c for c in self.candidates if Counter(self.edited(c)) == after]
        require(len(choices) == 1, "ambiguous or unsupported change")
        return choices[0]

    def edited(self, choice):
        if choice == "same":
            return self.factors
        require(choice in self.candidates, "unknown edit")
        i = int(choice.split(":")[0])
        f = self.factors[i]
        return (
            self.factors[:i]
            + (Factor(choice.split(">")[1], f.lhs, f.rhs),)
            + self.factors[i + 1 :]
        )

    def query(self, choice=None, goal="ledger"):
        """Emit a ledger, all differing keys, or one violating key for a proposal.

        One row per key with target, observed and each revised multiplicity.
        Only the independent factors change. A zero multiplicity is never divided out.
        """
        choices = self.candidates if choice is None else (choice,)
        require(goal in ("ledger", "differences", "witness"), "unknown goal")
        require(goal != "witness" or len(choices) == 1, "witness requires one proposal")
        raw = [f"a.{quoted(self.key)} AS k"]
        weights = []
        for i, f in enumerate(self.factors):
            raw.append(f"{f.expression(f.op)} AS n{i}")
            if f.op in OPS and f.op in OPTIONS:
                raw.append(f"{f.expression(OPTIONS[f.op][0])} AS alt{i}")
            weights.append(f.weight(i, f.op))
        original = " * ".join(weights) or "1::HUGEINT"
        totals = [f"sum({original}) AS m"]
        fields = [
            "coalesce(t.k, u.k) AS k",
            "coalesce(t.r, 0) AS expected",
            "coalesce(u.m, 0) AS observed",
        ]
        for j, action in enumerate(choices):
            revised = self.edited(action)
            delta = "0::HUGEINT"
            for i, (f, g) in enumerate(zip(self.factors, revised, strict=True)):
                if f != g:
                    # Only changed rows can contribute. Other joins can still mask them.
                    terms = weights.copy()
                    terms[i] = f"({f.weight(i, g.op)} - {weights[i]})"
                    delta = " * ".join(terms)
            totals.append(f"sum({delta}) AS d{j}")
            fields.append(f"coalesce(u.m + u.d{j}, 0) AS after_{j}")
        # Grouping includes a NULL output key (unexpected) and absent target keys.
        comma = ",\n         "
        sql = f"""WITH __ev_raw AS (
  SELECT {comma.join(raw)}
  FROM {quoted(self.base)} AS a
), __ev_effect AS (
  SELECT k,
         {comma.join(totals)}
  FROM __ev_raw GROUP BY k
), __ev_target AS (
  SELECT {quoted(self.output)} AS k,
    CASE WHEN count(*)=1 AND {quoted(self.output)} IS NOT NULL THEN 1
         ELSE error('roster must be unique and non-null') END AS r
  FROM {quoted(self.roster)} GROUP BY {quoted(self.output)}
), __ev_ledger AS (
  SELECT {comma.join(fields)}
  FROM __ev_target t FULL JOIN __ev_effect u ON t.k=u.k
)
SELECT * FROM __ev_ledger"""
        if goal == "witness":
            return sql + " WHERE after_0<>expected ORDER BY k NULLS FIRST LIMIT 1"
        if goal == "differences":
            return (
                sql
                + " WHERE observed<>expected"
                + "".join(f" OR after_{j}<>expected" for j in range(len(choices)))
            )
        return sql

    def replay(self, choice="same"):
        """Direct unfactored comparator on the same bound expression."""
        parts = [f"SELECT a.{quoted(self.key)} AS k FROM {quoted(self.base)} AS a"]
        filters = []
        for i, f in enumerate(self.edited(choice)):
            if f.op in OPS:
                filters.append(f"{f.lhs} {OPS[f.op]} {f.rhs}")
            else:
                kind = {"L": "LEFT", "I": "INNER", "E": "SEMI"}[f.op]
                # Replace the canonical right qualifier only (no string predicates).
                pred = f.rhs.replace('b."', f'r{i}."')
                parts.append(f"{kind} JOIN {quoted(f.lhs)} AS r{i} ON {pred}")
        if filters:
            parts.append("WHERE " + " AND ".join(filters))
        return " ".join(parts)


@dataclass
class _Source:
    table: str
    columns: dict[str, str]
    factors: list[Factor]


def _only(node, *keys):
    require(
        all(
            k in keys or v is None or v is False or v == []
            for k, v in node.args.items()
        ),
        "unsupported clause in " + node.key,
    )


def _alias(t):
    require(
        isinstance(t, e.Table) and isinstance(t.this, e.Identifier),
        "expected named input",
    )
    _only(t, "this", "alias")
    if t.args.get("alias"):
        _only(t.args["alias"], "this")
    return name(t.alias_or_name)


def _parts(expr):
    if isinstance(expr, e.Paren):
        return _parts(expr.this)
    if isinstance(expr, e.And):
        return _parts(expr.this) + _parts(expr.expression)
    return [expr]


def _column(node, scopes):
    require(
        isinstance(node, e.Column) and isinstance(node.this, e.Identifier),
        "expected column",
    )
    _only(node, "this", "table")
    c = name(node.name)
    for scope in scopes:
        found = [
            (a, src)
            for a, src in scope.items()
            if (not node.table or name(node.table) == a) and c in src.columns
        ]
        if found:
            require(len(found) == 1, "ambiguous column")
            a, src = found[0]
            return a, src.columns[c]
    raise ValueError("unbound column")


def _term(node, scopes, aliases):
    if isinstance(node, e.Column):
        a, c = _column(node, scopes)
        require(a in aliases, "dependent match")
        return aliases[a] + "." + quoted(c), aliases[a]
    if isinstance(node, e.Literal) and not node.is_string and node.this.isdigit():
        return node.this, None
    if (
        type(node) is e.Cast
        and node.to.this == e.DataType.Type.DATE
        and isinstance(node.this, e.Literal)
        and node.this.is_string
    ):
        from datetime import date

        literal = node.this.this
        require(date.fromisoformat(literal).isoformat() == literal, "invalid ISO date")
        return "DATE '" + literal + "'", None
    raise ValueError("unsupported comparison operand")


def _comparison(expr, scopes, aliases):
    op = expr.key.upper()
    require(op in OPS and isinstance(expr, e.Binary), "expected a simple comparison")
    l, a = _term(expr.this, scopes, aliases)
    r, b = _term(expr.expression, scopes, aliases)
    return Factor(op, l, r), {a, b} - {None}


class _Binder:
    def __init__(self, schema, views):
        self.schema = schema
        self.views = {name(k): v for k, v in views.items()}
        require(
            len(self.views) == len(views) and not self.views.keys() & schema.keys(),
            "shadowed input",
        )

    def source(self, t, stack):
        _alias(t)
        table = name(t.name)
        if table in self.views:
            require(table not in stack, "cyclic view")
            return self.select(self.views[table], stack | {table})
        require(table in self.schema, "unknown table")
        # A local struct can shadow a qualified outer column in a correlated
        # DuckDB subquery. Restrict this experiment to ordinary flat sources.
        require(
            all(
                re.fullmatch(r"(?:[A-Z]+|DECIMAL\(\d+,\d+\))", kind)
                and kind not in {"JSON", "VARIANT"}
                for kind in self.schema[table].values()
            ),
            "flat input columns required",
        )
        return _Source(table, {c: c for c in self.schema[table]}, [])

    def select(self, text, stack):
        stmts = sg.parse(text, read="duckdb")
        require(
            len(stmts) == 1 and isinstance(stmts[0], e.Select), "one SELECT required"
        )
        q = stmts[0]
        _only(q, "expressions", "from_", "joins", "where")
        require(q.args.get("from_"), "missing FROM")
        left = q.args["from_"].this
        a = _alias(left)
        src = self.source(left, stack)
        scope = {a: src}
        factors = list(src.factors)

        def branch(t, cond, op, nested=False):
            b = _alias(t)
            require(b not in scope, "ambiguous alias")
            right = self.source(t, stack)
            require(not right.factors, "right input must be a direct projection")
            resolutions = [{b: right}, scope] if nested else [{**scope, b: right}]
            terms = []
            links = 0
            for term in _parts(cond):
                f, refs = _comparison(term, resolutions, {a: "a", b: "b"})
                if refs == {"a", "b"}:
                    require(f.op == "EQ", "expected equality")
                    links += 1
                else:
                    require(refs == {"b"}, "expected right-local condition")
                terms.append(f"{f.lhs} {OPS[f.op]} {f.rhs}")
            require(links == 1, "one independent equality required")
            factors.append(Factor(op, right.table, " AND ".join(terms)))
            if op != "E":
                scope[b] = right

        for join in q.args.get("joins", []):
            _only(join, "this", "on", "side", "kind")
            op = {
                ("", ""): "I",
                ("", "INNER"): "I",
                ("LEFT", ""): "L",
                ("LEFT", "OUTER"): "L",
                ("", "SEMI"): "E",
            }.get((join.side, join.kind))
            require(op and join.args.get("on"), "unsupported join")
            branch(join.this, join.args["on"], op)

        filters = []
        if q.args.get("where"):
            for term in _parts(q.args["where"].this):
                if isinstance(term, e.Exists):
                    sub = term.this
                    require(isinstance(sub, e.Select), "unsupported EXISTS")
                    _only(sub, "expressions", "from_", "where")
                    require(
                        len(sub.expressions) == 1
                        and sub.expressions[0].is_int
                        and sub.args.get("from_")
                        and sub.args.get("where"),
                        "unsupported EXISTS shape",
                    )
                    branch(sub.args["from_"].this, sub.args["where"].this, "E", True)
                else:
                    f, refs = _comparison(
                        term,
                        [scope],
                        {alias: ("a" if alias == a else "b") for alias in scope},
                    )
                    require(refs == {"a"}, "dependent filter")
                    filters.append(f)

        columns = {}
        for projection in q.expressions:
            if isinstance(projection, e.Star) or (
                isinstance(projection, e.Column) and projection.is_star
            ):
                if isinstance(projection, e.Star):
                    require(len(scope) == 1, "ambiguous star")
                    _only(projection)
                else:
                    _only(projection, "this", "table")
                    require(name(projection.table) == a, "right projection")
                    _only(projection.this)
                require(not columns.keys() & src.columns.keys(), "duplicate projection")
                columns.update(src.columns)
            else:
                owner, c = _column(projection.unalias(), [scope])
                require(owner == a, "dependent output")
                out = name(projection.alias_or_name)
                require(out not in columns, "duplicate projection")
                columns[out] = c
        return _Source(src.table, columns, factors + filters)


def compile_report(sql, schema, roster, views=None):
    """Bind a one-column membership contract, tracing through view projections."""
    roster = name(roster)
    require(
        roster in schema and len(schema[roster]) == 1,
        "one declared roster column required",
    )
    output, kind = next(iter(schema[roster].items()))
    src = _Binder(schema, views or {}).select(sql, set())
    require(output in src.columns, "no roster key in report")
    key = src.columns[output]
    require(
        kind in INTEGERS and kind == schema[src.table][key], "incompatible key type"
    )
    require(
        roster != src.table and all(f.lhs != roster for f in src.factors),
        "roster must be independent of report",
    )
    return Report(src.table, key, roster, output, tuple(src.factors))
