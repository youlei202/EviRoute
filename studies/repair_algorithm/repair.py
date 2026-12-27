"""Repair one list from the user's text, logical schema, raw model queries and a charged callback.

No database handle, reference SQL, task ID, correction metadata or other model output.
"""

import itertools
import re

from sqlglot import exp, parse_one
from sqlglot.errors import SqlglotError


def columns(schema):
    # Some upstream schemas contain suffix fragments. Take only the leading identifier.
    tables = {}
    for group in schema.casefold().split("|"):
        if ":" not in group:
            continue
        name, cols = map(str.strip, group.split(":", 1))
        if not name.isidentifier() or name.startswith("sqlite_"):
            continue
        tables[name] = sorted(
            {
                m.group()
                for token in cols.split(",")
                if (m := re.fullmatch("[a-z_][a-z0-9_]*", token.strip()))
            }
        )
    return tables


def stem(s):
    return s[:-3] + "y" if s.endswith("ies") else s.removesuffix("s")


def words(s):
    return {stem(w) for w in re.findall("[a-z0-9]+", s.casefold())}


def parse(sql):
    try:
        stmt = parse_one(sql, read="sqlite")
        if isinstance(stmt, exp.Select):
            return stmt
    except (SqlglotError, ValueError, RecursionError):
        pass


def render(stmt):
    return stmt.sql(dialect="sqlite", comments=False)


def local_tables(stmt):
    items = [stmt.args.get("from_"), *stmt.args.get("joins", [])]
    return {
        t.this.alias_or_name.casefold(): t.this.name.casefold()
        for t in items
        if t and isinstance(t.this, exp.Table)
    }


def invalid(stmt, schema):
    if not stmt:
        return []
    scope = local_tables(stmt)
    if not scope or not set(scope.values()) <= schema.keys():
        return []
    alias = {e.alias.casefold() for e in stmt.expressions if e.alias}
    missing = []
    for c in stmt.find_all(exp.Column):
        if c.find_ancestor(exp.Select) is not stmt or c.is_star:
            continue
        x, t = c.name.casefold(), c.table.casefold()
        if t and t in scope:
            if x not in schema[scope[t]]:
                missing.append((scope[t], x))
        elif not t and x not in alias and len(scope) == 1:
            n = next(iter(scope.values()))
            if x not in schema[n]:
                missing.append((n, x))
    return list(dict.fromkeys(missing))


def aggregate(e):
    return e.find(exp.AggFunc) is not None


def phrasing(question, stmt):
    """Distinguish sorting criteria from output columns, and dimensions from measures."""
    q = question.casefold()
    query = stmt.copy()
    rules = []
    z = query.expressions
    order = query.args.get("order")
    agg = [x for x in z if aggregate(x)]
    plain = [x for x in z if not aggregate(x)]
    requested = re.search(
        r"\b(how many|how much|number of|count of|total of|sum of|along with|and (?:their|its|the|the total|a) (?:number|count|total|sum))\b",
        q,
    )
    ranking = re.search(
        r"\b(most|fewest|least|highest|lowest|largest|smallest|greatest|top|maximum|minimum|biggest|popular|common)\b",
        q,
    )
    if plain and agg and ranking and order and query.args.get("limit"):
        # The ranking aggregate is auxiliary unless explicitly requested before/after the ranking cue.
        asked = (
            requested
            and requested.start() < ranking.start()
            or re.search(r"\band (?:the |their |its )?(?:number|count|sum|total|how many)\b", q)
        )
        asked = asked or re.search(
            r"(?:,|and|with)\s+(?:the\s+|their\s+|its\s+)?(?:number of|sum of|count of|how many)\b",
            q,
        )
        if not asked and all(isinstance(t.unalias(), (exp.Count, exp.Sum)) for t in agg):
            aliases = {t.alias.casefold(): t.unalias() for t in agg if t.alias}
            for c in list(order.find_all(exp.Column)):
                if not c.table and c.name.casefold() in aliases:
                    c.replace(aliases[c.name.casefold()].copy())
            query.set("expressions", plain)
            rules.append("ranking_projection")
    elif plain and agg and query.args.get("group") and not order and len(plain) == 1:
        cue = re.search(r"\b(for|in|by|of|among) (?:each|every|different|various)\b", q)
        metric = re.search(
            r"\b(average|avg|max|min|maximum|minimum|total|sum|number of|count of|how many)\b", q
        )
        if (
            cue
            and metric
            and metric.start() < cue.start()
            and not re.search(r"\b(and|with|along)\b|,", q[: metric.start()])
        ):
            if any(isinstance(t.unalias(), exp.Count) for t in agg):
                if q.strip().startswith("count "):
                    return query, rules
                if z != agg + plain:
                    query.set("expressions", agg + plain)
                    rules.append("measure_first")
            else:
                query.set("expressions", agg)
                rules.append("measure_only")
    return query, rules


def nocase(stmt):
    q = stmt.copy()
    changed = False
    for eq in q.find_all(exp.EQ):
        if (
            isinstance(eq.left, exp.Column)
            and isinstance(eq.right, exp.Literal)
            and eq.right.is_string
        ):
            val = eq.right.this
            if re.search("[a-zA-Z]", val):
                eq.set("this", exp.Collate(this=eq.left.copy(), expression=exp.var("NOCASE")))
                changed = True
    return q, changed


def bridge(stmt, schema):
    """Insert a missing bridge when an entity-qualified FK cannot denote the joined entity."""
    stmt = stmt.copy()
    scope = local_tables(stmt)
    if not set(scope.values()) <= schema.keys():
        return stmt, False
    joins = stmt.args.get("joins", [])
    if len(joins) != 1:
        return stmt, False
    j = joins[0]
    on = j.args.get("on")
    if not isinstance(on, exp.EQ) or not all(
        isinstance(t, exp.Column) and t.table.casefold() in scope for t in (on.left, on.right)
    ):
        return stmt, False
    a, b = on.left, on.right
    if a.table.casefold() == j.this.alias_or_name.casefold():
        a, b = b, a
    x, y = scope[a.table.casefold()], scope[b.table.casefold()]
    if x == y:
        return stmt, False
    name = b.name.casefold()
    tokens = words(name) - {"id", "code", "key", "no", "number"}
    if not tokens or words(x) & tokens or not name.endswith(("id", "code", "key", "no", "number")):
        return stmt, False
    paths = []
    for k, fields in schema.items():
        if k in scope or k in scope.values() or not words(k) <= tokens:
            continue
        for pk in fields:
            if pk not in ("id", stem(k) + "_id", name):
                continue
            for fk in fields:
                if (
                    fk != pk
                    and words(x) <= words(fk)
                    and (fk.endswith(("_id", "_key", "_code", stem(x))) or fk == a.name.casefold())
                ):
                    paths.append((k, pk, fk))
    if len(paths) != 1:
        return stmt, False
    k, pk, fk = paths[0]
    middle = exp.Join(
        this=exp.Table(this=exp.to_identifier(k)),
        on=exp.EQ(this=a.copy(), expression=exp.column(fk, table=k)),
    )
    j.set("on", exp.EQ(this=exp.column(pk, table=k), expression=b.copy()))
    stmt.set("joins", [middle, j])
    return stmt, True


def probe_pairs(table, fields, probe, literal=None):
    """One charged aggregate. Equality under observed rows identifies hypotheses, not a proof."""
    if len(fields) < 2 or len(fields) > 25:
        return None
    tests = list(itertools.combinations(fields, 2))
    terms = ["COUNT(*)"]
    for a, b in tests:
        c = f'("{a}" IS "{b}" AND typeof("{a}")=typeof("{b}"))'
        terms.extend(
            (
                f"SUM(NOT {c})",
                f'MIN(CASE WHEN {c} THEN "{a}" END) IS NOT MAX(CASE WHEN {c} THEN "{a}" END)',
            )
        )
    if literal:
        column, value = literal
        value = value.replace("'", "''")
        terms.append(f"""SUM("{column}" = '{value}' COLLATE NOCASE)""")
    ans = probe("SELECT " + ",".join(terms) + f' FROM "{table}"')
    if not ans or len(ans) != 1 or len(ans[0]) != len(terms):
        return None
    data = ans[0]
    if literal and not data[-1]:
        return None
    options = []
    for i, (a, b) in enumerate(tests):
        missed, vary = data[1 + 2 * i : 3 + 2 * i]
        if vary and missed is not None and missed <= 1:
            options.append((missed, a, b))
    if not options:
        return None
    options.sort()
    if len(options) > 1 and options[0][0] == options[1][0]:
        return None
    return options[0][1:]


def rewrite_field(stmt, table, x, y):
    clone = stmt.copy()
    scope = local_tables(clone)
    for c in clone.find_all(exp.Column):
        if c.find_ancestor(exp.Select) is not clone:
            continue
        if c.name.casefold() != x:
            continue
        if c.table and scope.get(c.table.casefold()) != table:
            continue
        c.set("this", exp.to_identifier(y, quoted=True))
    return clone


def contradiction(stmt):
    """For conjunctive filters on one child attribute require both labels across rows."""
    clause = stmt.args.get("where")
    if not clause or stmt.args.get("group") or stmt.args.get("limit") or not stmt.args.get("joins"):
        return stmt, False
    node = clause.this
    if not isinstance(node, exp.And):
        return stmt, False
    l, r = node.left, node.right
    if not isinstance(l, exp.EQ) or not isinstance(r, exp.EQ) or l.left != r.left:
        return stmt, False
    if (
        not isinstance(l.left, exp.Column)
        or not all(isinstance(z, exp.Literal) and z.is_string for z in [l.right, r.right])
        or l.right == r.right
    ):
        return stmt, False
    if not all(
        isinstance(x.unalias(), exp.Column) and not x.unalias().is_star for x in stmt.expressions
    ):
        return stmt, False
    alt = stmt.copy()
    key = l.left.copy()
    alt.set(
        "where",
        exp.Where(this=exp.In(this=key.copy(), expressions=[l.right.copy(), r.right.copy()])),
    )
    alt.set("group", exp.Group(expressions=[e.unalias().copy() for e in stmt.expressions]))
    alt.set(
        "having",
        exp.Having(
            this=exp.EQ(
                this=exp.Count(this=exp.Distinct(expressions=[key])),
                expression=exp.Literal.number(2),
            )
        ),
    )
    return alt, True


def shape_alignment(question, stmt):
    """Align the returned attributes with an explicitly ordered list of output phrases."""
    q = question.casefold()
    expected = re.split(r"\b(?:of|who|for|from|that|where|with)\b", q)[0]
    if "," not in expected or " and " not in expected:
        return stmt, False
    fields = stmt.expressions
    if not all(isinstance(t.unalias(), exp.Column) and not t.unalias().is_star for t in fields):
        return stmt, False
    slots = [words(z) for z in re.split(r",(?:\s*and\s*)?|\band\b", expected) if z.strip()]
    if len(slots) != len(fields) or len(slots) > 6:
        return stmt, False
    terms = [words(t.unalias().name) for t in fields]

    def overlap(order):
        return sum(len(slots[i] & terms[j]) for i, j in enumerate(order))

    raw = tuple(range(len(slots)))
    scores = sorted(((overlap(o), o) for o in itertools.permutations(raw)), reverse=True)
    if scores[0][0] <= scores[1][0] or scores[0][1] == raw:
        return stmt, False
    out = stmt.copy()
    out.set("expressions", [fields[i].copy() for i in scores[0][1]])
    return out, True


def multi_role(stmt):
    """For ranking a numeric attribute, row counts per identifier may erase the attribute."""
    if len(stmt.expressions) != 1 or not isinstance(
        stmt.expressions[0].unalias(), (exp.Max, exp.Min)
    ):
        return None
    t = stmt.args.get("from_")
    if not t or not isinstance(t.this, exp.Subquery):
        return None
    sub = t.this.this
    if (
        not isinstance(sub, exp.Select)
        or len(sub.expressions) != 1
        or not isinstance(sub.expressions[0].unalias(), exp.Count)
    ):
        return None
    group = sub.args.get("group")
    if (
        not group
        or sub.args.get("having")
        or sub.args.get("limit")
        or not all(c.name.casefold().endswith("id") for c in group.expressions)
    ):
        return None
    field = sub.expressions[0].find(exp.Column)
    if not field:
        return None
    out = sub.copy()
    out.set("group", None)
    out.set("expressions", [type(stmt.expressions[0].unalias())(this=field.copy())])
    return out


def sqlite_shape(stmt, tables):
    """Repair grammar errors only if the schema or an equijoin resolves the choice."""
    out = stmt.copy()
    actions = []
    scope = local_tables(out)
    if not set(scope.values()) <= tables.keys():
        return stmt, actions
    equalities = {}
    for join in out.args.get("joins", []):
        e = join.args.get("on")
        if not isinstance(e, exp.EQ) or not all(
            isinstance(z, exp.Column) for z in [e.left, e.right]
        ):
            continue
        if e.left.name.casefold() != e.right.name.casefold():
            continue
        equalities[e.left.name.casefold()] = (e.left.table.casefold(), e.right.table.casefold())
    for col in out.find_all(exp.Column):
        if col.find_ancestor(exp.Select) is not out or col.table:
            continue
        name = col.name.casefold()
        links = equalities.get(name)
        if not links or len(set(links)) != 2:
            continue
        names = {alias for alias, t in scope.items() if name in tables[t]}
        if set(links) == names:
            col.set("table", exp.to_identifier(links[0]))
            actions = ["qualify"]
    if len(out.expressions) == 1:
        c = out.expressions[0].unalias()
        if (
            isinstance(c, exp.Count)
            and isinstance(c.this, exp.Distinct)
            and len(c.this.expressions) > 1
        ):
            out.set(
                "expressions",
                [exp.Count(this=exp.Distinct(expressions=[z.copy()])) for z in c.this.expressions],
            )
            actions.append("distinct_counts")
    return out, actions


def improve(stmt, question, tables):
    out, rules = phrasing(question, stmt)
    out, extra = sqlite_shape(out, tables)
    rules += extra
    for transform, name in (
        (lambda x: bridge(x, tables), "entity_bridge"),
        (contradiction, "cooccurrence"),
        (lambda x: shape_alignment(question, x), "output_order"),
    ):
        out, changed = transform(out)
        if changed:
            rules += [name]
    return out, rules


def lone_table(stmt):
    if not stmt:
        return None
    names = local_tables(stmt)
    return next(iter(names.values())) if len(names) == 1 else None


def matched_facet(question, raw, tables):
    """Locate a point lookup whose relation and field receive independent support."""
    focus = words(re.split(r"\b(of|for|corresponds|named|called)\b", question.casefold())[0])
    options = []
    for p in raw:
        table = lone_table(p)
        if (
            not table
            or table not in tables
            or len(p.expressions) != 1
            or p.args.get("group")
            or p.args.get("limit")
        ):
            continue
        output = p.expressions[0].unalias()
        if not isinstance(output, exp.Column) or output.is_star:
            continue
        w = p.args.get("where")
        if not w or not isinstance(w.this, exp.EQ):
            continue
        x, y = w.this.left, w.this.right
        if not isinstance(x, exp.Column) or not isinstance(y, exp.Literal) or not y.is_string:
            continue
        field = x.name.casefold()
        if field not in tables[table] or len(tables[table]) > 20:
            continue
        if not re.search("[a-zA-Z]", y.this) or y.this.casefold() not in question.casefold():
            continue
        if focus & words(output.name):
            continue
        options.append((int(stem(table) == field), p, table, field, y.this))
    return (
        max(options, key=lambda t: t[0])
        if options and len({lone_table(p) for p in raw}) >= 2
        else None
    )


def same_skeleton(left, right):
    if not left or not right:
        return False
    a, b = left.copy(), right.copy()
    for stmt in (a, b):
        for alias in list(stmt.find_all(exp.Alias)):
            alias.replace(alias.this.copy())
    ca = list(a.find_all(exp.Column))
    cb = list(b.find_all(exp.Column))
    if len(ca) != len(cb):
        return False
    terms = {
        (c.name.casefold(), d.name.casefold())
        for c, d in zip(ca, cb)
        if c.name.casefold() != d.name.casefold()
    }
    if len(terms) != 1:
        return False
    for c, d in zip(ca, cb):
        if c.name.casefold() != d.name.casefold():
            d.set("this", c.this.copy())
    return a == b


def decision(question, schema, queries, probe=None, repair_type=None):
    original = queries[:2]
    if not original:
        return [], ["empty"]
    tables = columns(schema)
    raw = [parse(s) for s in queries]
    head = raw[0]
    if not head:
        return original, ["fallback"]
    first, rules = improve(head, question, tables)
    bad = invalid(first, tables)
    if len(bad) == 1 and probe is not None:
        table, name = bad[0]
        pair = probe_pairs(table, tables[table], probe)
        if pair:
            changed, _ = nocase(first)
            fixed = [render(rewrite_field(changed, table, name, y)) for y in pair]
            return (
                fixed
                if repair_type in ("swap", "replacement", "imputation")
                and not first.args.get("limit")
                else fixed[:1]
            ), rules + ["recover_field"]
    if probe is not None and not bad and not rules:
        pick = matched_facet(question, raw, tables)
        if pick:
            _, p, t, key, value = pick
            pair = probe_pairs(t, tables[t], probe, (key, value))
            if pair and key not in pair:
                new, _ = nocase(p)
                new.set("expressions", [exp.column(pair[0], quoted=True)])
                return [render(new)], ["point_lookup"]
        elif lone_table(first) in tables and len(first.expressions) == 1:
            t = lone_table(first)
            output = first.expressions[0].unalias()
            if (
                not first.args.get("where")
                and isinstance(output, exp.Count)
                and isinstance(output.this, exp.Distinct)
                and (key := output.find(exp.Column))
                and not words(key.name) & words(question)
            ):
                pair = probe_pairs(t, tables[t], probe)
                if pair:
                    new = rewrite_field(first, t, key.name.casefold(), pair[0])
                    return [render(new)], ["distinct_role"]
    numeric = multi_role(first)
    if numeric:
        return [render(numeric), queries[0]], ["measure_attribute"]
    if rules:
        a, _ = nocase(first)
        first_fixed = render(a)
        if "measure_only" in rules or "measure_first" in rules:
            alt = first.copy()
            other = [t for t in head.expressions if not aggregate(t)]
            agg = [t for t in head.expressions if aggregate(t)]
            alt.set("expressions", agg + other if "measure_only" in rules else agg)
            return [first_fixed, queries[0] if "measure_first" in rules else render(alt)], rules
        if len(raw) > 1 and raw[1]:
            second, _ = improve(raw[1], question, tables)
            second, _ = nocase(second)
            return [first_fixed, render(second)], rules
        return [first_fixed, queries[0]], rules
    if len(raw) > 2 and raw[1] and not same_skeleton(head, raw[1]):
        for i in range(2, len(raw)):
            if same_skeleton(head, raw[i]) and not invalid(raw[i], tables):
                h1, _ = nocase(head)
                h2, _ = nocase(raw[i])
                return [render(h1), render(h2)], ["structural_pair"]
    revised = []
    for old, stmt in zip(original, raw):
        if stmt:
            alt, change = nocase(stmt)
            if change:
                revised.append(render(alt))
                continue
        revised.append(old)
    return revised, ["casefold" if revised != original else "keep"]


def repair(question, schema, queries, probe=None, repair_type=None):
    try:
        return decision(question, schema, queries, probe, repair_type)[0]
    except (
        SqlglotError,
        TypeError,
        KeyError,
        ValueError,
        AttributeError,
        IndexError,
        RecursionError,
    ):
        return queries[:2]
