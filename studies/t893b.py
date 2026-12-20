"""Compile a key-preservation audit on trusted read-only, typed dbt snapshots.

This research adapter accepts a narrow, pre-bound deterministic SELECT fragment.
Caller attests the explicit upstream roster against the same immutable snapshot.
No business key, site, old version or measured counts are guessed from data.
"""

from dataclasses import dataclass

import sqlglot
from sqlglot import exp as e
from t73_catalog import require
from t81 import name, quoted

PLANS = ("replay", "row", "group", "rule", "key_rule")


def sql(node):
    return node.sql(dialect="duckdb", comments=False)


def allowed(node, keys):
    require(
        not any(v and k not in keys for k, v in node.args.items()),
        "unsupported SQL shape",
    )


def table(t):
    require(
        isinstance(t, e.Table) and isinstance(t.this, e.Identifier),
        "physical name or CTE required",
    )
    allowed(t, {"this", "alias"})
    if t.args.get("alias"):
        allowed(t.args["alias"], {"this"})
    return name(t.name)


def left_source(s):
    require(isinstance(s, e.Select) and s.args.get("from_"), "no primary source")
    return s.args["from_"].this


def passthrough(s, keys):
    allowed(s, {"expressions", "from_", "with_", "joins"})
    a = name(left_source(s).alias_or_name)
    for x in s.expressions:
        for n in x.walk():
            if isinstance(n, e.AggFunc):
                require(isinstance(n.parent, e.Window), "collapsing projection")
            elif isinstance(n, e.Func):
                require(isinstance(n, (e.Coalesce,)), "unverified function")
            require(
                not isinstance(n, (e.Subquery, e.Select, e.Explode, e.Unnest, e.Star)),
                "non-scalar projection",
            )
    for k in keys:
        cols = [x for x in s.expressions if x.alias_or_name.lower() == k]
        require(len(cols) == 1, "missing or ambiguous business key")
        c = cols[0].unalias()
        require(
            isinstance(c, e.Column)
            and name(c.name) == k
            and (c.table.lower() == a or (not c.table and not s.args.get("joins"))),
            "business key not passed through",
        )


def attest(db, roster, keys):
    """One common input validation, independent of the report or its proposals."""
    require(keys and len(set(keys)) == len(keys), "empty/repeated business key")
    ks = ",".join(map(quoted, keys))
    bad = " OR ".join(quoted(k) + " IS NULL" for k in keys)
    n, nn, nd = db.execute(f"""SELECT count(*),count(*) FILTER(WHERE {bad}),
        count(DISTINCT ({ks})) FROM {quoted(roster)}""").fetchone()
    require(nn == 0 and n == nd, "non-unique or null roster key")
    return n


@dataclass(frozen=True)
class Branch:
    relation: str
    column: str
    probe: str
    left: bool


@dataclass(frozen=True)
class Audit:
    source: str
    keys: tuple
    ctes: tuple
    branches: tuple
    root: e.Select
    owner: str

    @property
    def probes(self):
        return tuple(dict.fromkeys(b.probe for b in self.branches))

    @property
    def plans(self):
        return range(len(self.branches) + 1)

    @property
    def labels(self):
        return ["current"] + [
            f"{i}:{b.relation}:" + ("LEFT>INNER" if b.left else "INNER>LEFT")
            for i, b in enumerate(self.branches, 1)
        ]

    def choose(self, plan):
        require(plan in PLANS, "unknown plan")
        if plan == "key_rule" and set(self.keys) <= set(self.probes):
            return "row"
        if plan in ("rule", "key_rule"):
            return (
                "group" if len(self.probes) == 1 and len(self.branches) > 1 else "row"
            )
        return plan

    def version(self, j):
        """Render a real SQL version solely for the direct replay baseline."""
        require(j in self.plans, "unknown candidate")
        t = self.root.copy()
        if j:
            scope = (
                t
                if not self.owner
                else next(c.this for c in t.ctes if name(c.alias) == self.owner)
            )
            x = scope.args["joins"][j - 1]
            left = self.branches[j - 1].left
            x.set("kind", "INNER" if left else None)
            x.set("side", None if left else "LEFT")
        return sql(t)

    def replay(self, n):
        # A flip is monotone for every key. Counts of distinct keys and
        # output rows suffice for both totals and changes, without a key join.
        ks = ",".join(map(quoted, self.keys))
        return " UNION ALL ".join(
            f"SELECT {i} AS candidate,{n}-d AS missing,t-d AS extra FROM "
            f"(SELECT count(*) AS t,count(DISTINCT ({ks})) AS d FROM ({self.version(i)}) v) u"
            for i in self.plans
        )

    def counts(self, grouped, detail=False):
        # Group by *all* left-side equality arguments, including nulls. The
        # joins to right counts still use ordinary equality (NULL never matches).
        q = quoted
        probes = self.probes
        select = ", ".join(f"{q(k)} AS p{i}" for i, k in enumerate(probes))
        keys = ", ".join(f"{q(k)} AS b{i}" for i, k in enumerate(self.keys))
        if detail and not grouped:
            select += ", " + keys
        w = "count(*)" if grouped else "1"
        src = f"SELECT {select},{w} AS copies FROM {q(self.source)}"
        if grouped:
            src += " GROUP BY ALL"
        definitions = list(self.ctes)
        joins = []
        for i, b in enumerate(self.branches):
            joins.append(f"""LEFT JOIN (SELECT {q(b.column)} AS v,count(*) AS n
                    FROM {q(b.relation)} GROUP BY 1) r{i}
                    ON a.p{probes.index(b.probe)}=r{i}.v""")
        fields = []
        for j in self.plans:
            factors = []
            for i, b in enumerate(self.branches):
                default = 1 if b.left != (j == i + 1) else 0
                factors.append(f"coalesce(r{i}.n,{default})")
            fields.append(" * ".join(factors) + f" AS m{j}")
        body = f"SELECT a.*,{','.join(fields)} FROM ({src}) a " + " ".join(joins)
        definitions.append("__ev_evidence AS (" + body + ")")
        prefix = "WITH " + ",\n".join(definitions) + "\n"
        if detail:
            out = ",".join(
                [f"b{i}" for i in range(len(self.keys))] + [f"m{j}" for j in self.plans]
            )
            if not grouped:
                return prefix + f"SELECT {out} FROM __ev_evidence"
            on = " AND ".join(
                f"d.{q(k)} IS NOT DISTINCT FROM h.p{i}" for i, k in enumerate(probes)
            )
            lhs = ", ".join(f"d.{q(k)} AS b{i}" for i, k in enumerate(self.keys))
            rhs = ", ".join(f"h.m{j}" for j in self.plans)
            return (
                prefix
                + f"SELECT {lhs},{rhs} FROM {q(self.source)} d JOIN __ev_evidence h ON {on}"
            )
        totals = []
        for j in self.plans:
            totals.extend(
                [
                    f"coalesce(sum(if(m{j}=0,copies,0)),0)",
                    f"coalesce(sum(greatest(m{j}-1,0)*copies),0)",
                ]
            )
        return prefix + "SELECT " + ",".join(totals) + " FROM __ev_evidence"

    def query(self, plan, n):
        choice = self.choose(plan)
        return self.replay(n) if choice == "replay" else self.counts(choice == "group")

    def execute(self, db, plan, n):
        rows = db.execute(self.query(plan, n)).fetchall()
        if self.choose(plan) == "replay":
            ordered = sorted(rows)
            require(
                [r[0] for r in ordered] == list(self.plans), "incomplete direct audit"
            )
            counts = [tuple(r[1:]) for r in ordered]
        else:
            require(
                len(rows) == 1 and len(rows[0]) == 2 * len(self.plans),
                "incomplete factored audit",
            )
            counts = list(zip(rows[0][::2], rows[0][1::2], strict=True))
        return self.receipt(counts, n)

    def receipt(self, counts, n):
        require(len(counts) == len(self.plans), "incomplete candidates")
        result = {}
        for j, (label, pair) in enumerate(zip(self.labels, counts, strict=True)):
            m, x = pair
            require(0 <= m <= n and x >= 0 and (m < n or not x), "invalid totals")
            if j:
                sign = 1 if self.branches[j - 1].left else -1
                require(
                    sign * (m - counts[0][0]) >= 0 and sign * (x - counts[0][1]) <= 0,
                    "non-monotone join toggle",
                )
            # A single INNER/LEFT switch changes every key in the same
            # direction. Thus the intersection is the smaller error mass.
            result[label] = {
                "after": [m, x],
                "pass": m == x == 0,
                "resolved": [max(0, u - v) for u, v in zip(counts[0], pair)],
                "retained": [min(u, v) for u, v in zip(counts[0], pair)],
                "introduced": [max(0, v - u) for u, v in zip(counts[0], pair)],
            }
        return result


def compile_audit(text, roster, keys):
    """A deterministic snapshot with binary equality of like-typed columns.

    Inner CTEs on the right may filter or aggregate, but must be independent
    bound relations. No joins feeding projected keys except in the target block.
    """
    roster = name(roster)
    keys = tuple(map(name, keys))
    require(keys and len(set(keys)) == len(keys), "missing or duplicated key")
    parsed = sqlglot.parse(text, read="duckdb")
    require(len(parsed) == 1 and isinstance(parsed[0], e.Select), "one query")
    t = parsed[0]
    if t.args.get("with_"):
        allowed(t.args["with_"], {"expressions"})
    ctes = {}
    for c in t.ctes:
        allowed(c, {"this", "alias"})
        allowed(c.args["alias"], {"this"})
        k = name(c.alias)
        require(
            k not in ctes and k != roster and isinstance(c.this, e.Select),
            "CTE shadow or non-select",
        )
        require(not c.this.args.get("with_"), "nested CTE")
        ctes[k] = c
    core = t
    owner = ""
    passthrough(t, keys)
    if not t.args.get("joins"):
        owner = table(left_source(t))
        require(owner in ctes and owner == list(ctes)[-1], "missing target join block")
        core = ctes[owner].this
        passthrough(core, keys)
    require(core.args.get("joins"), "no joins")
    a = left_source(core)
    src = table(a)
    alias = name(a.alias_or_name)
    if src != roster:
        require(src in ctes, "roster mismatch")
        base = ctes[src].this
        allowed(base, {"expressions", "from_"})
        require(
            len(base.expressions) == 1
            and isinstance(base.expressions[0], e.Star)
            and not any(base.expressions[0].args.values())
            and table(left_source(base)) == roster,
            "must preserve roster exactly",
        )
    branches = []
    aliases = {alias}
    for join in core.args["joins"]:
        allowed(join, {"kind", "side", "on", "this"})
        require(
            join.side in ("LEFT", "")
            and join.kind in ("", "INNER", "OUTER")
            and (join.side, join.kind) not in (("", "OUTER"), ("LEFT", "INNER")),
            "unsupported join",
        )
        on = join.args.get("on")
        require(isinstance(on, e.EQ), "expected one ordinary equality")
        r = join.this
        rel = table(r)
        ra = name(r.alias_or_name)
        require(ra not in aliases and rel != owner, "alias collision")
        aliases.add(ra)
        lcol, rcol = on.this, on.expression
        require(
            all(
                isinstance(c, e.Column) and not c.db and not c.catalog
                for c in (lcol, rcol)
            ),
            "computed join key",
        )
        if rcol.table.lower() == alias:
            lcol, rcol = rcol, lcol
        require(
            lcol.table.lower() == alias and rcol.table.lower() == ra, "dependent join"
        )
        branches.append(
            Branch(rel, name(rcol.name), name(lcol.name), join.side == "LEFT")
        )
    return Audit(
        roster,
        keys,
        tuple(sql(c) for k, c in ctes.items() if k != owner),
        tuple(branches),
        t,
        owner,
    )
