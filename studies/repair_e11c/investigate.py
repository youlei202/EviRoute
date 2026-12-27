"""Budgeted semantic checks. No access to references, model IDs or database IDs."""
import collections
import itertools
import json
import re
from sqlglot import exp, parse_one
from sqlglot.errors import SqlglotError

SAMPLE = 192
SCAN = 50000
TABLES = 6
WIDTH = 24
LITERALS = 5


def quote(s):
    return '"' + s.replace('"', '""') + '"'


def literal(s):
    return "'" + s.replace("'", "''") + "'"


def tokens(s):
    return {x.casefold().rstrip('s') for x in re.findall(
        r'[A-Z]+(?=[A-Z][a-z]|\W|$)|[A-Z]?[a-z]+|\d+', s) if len(x) >= 2}


def schema_of(s):
    names = {}
    for chunk in s.split('|'):
        t, fields = chunk.split(':', 1)
        names[t.strip()] = [k.strip() for k in fields.split(',')]
    return names


def targets(sqls, names, question):
    tables = {t.casefold(): t for t in names}
    mentioned, cols, probes, joins = [], [], [], []
    for q in dict.fromkeys(sqls):
        try:
            root = parse_one(q, read='sqlite')
        except (SqlglotError, RecursionError, ValueError, TypeError):
            continue
        if not root:
            continue
        for scope in root.find_all(exp.Select):
            sources = [scope.args.get('from_'), *scope.args.get('joins', [])]
            local = {}
            for source in sources:
                if not source or not isinstance(source.this, exp.Table):
                    continue
                tab = source.this
                name = tables.get(tab.name.casefold())
                if name:
                    local[tab.alias_or_name.casefold()] = name
                    mentioned.append(name)

            def field(node):
                while isinstance(node, (exp.Paren, exp.Collate, exp.Cast, exp.Lower, exp.Upper)):
                    node = node.this
                if not isinstance(node, exp.Column):
                    return None
                hits = [(t, c) for a, t in local.items()
                        if not node.table or node.table.casefold() == a
                        for c in names[t] if c.casefold() == node.name.casefold()]
                return hits[0] if len(hits) == 1 else None

            for node in scope.find_all(exp.Column):
                if node.find_ancestor(exp.Select) is scope and (key := field(node)):
                    cols.append(key)
            for atom in scope.find_all(exp.EQ, exp.Like, exp.In):
                if atom.find_ancestor(exp.Select) is not scope:
                    continue
                left, right = atom.this, atom.expression
                if isinstance(left, exp.Literal):
                    left, right = right, left
                f = field(left)
                if not f:
                    continue
                g = field(right)
                if g and g[0] != f[0] and isinstance(atom, exp.EQ):
                    joins.append((f, g))
                values = atom.expressions if isinstance(atom, exp.In) else [right]
                for v in values:
                    if not isinstance(v, exp.Literal):
                        continue
                    s = str(v.this).strip('%')
                    if s and len(s) <= 80 and not re.search(r'[\x00-\x1f]', s):
                        probes.append((f, s))
    asked = tokens(question)
    fields = collections.Counter(cols)
    focus = list(dict.fromkeys(mentioned))
    # Add overlooked relations with fields matching the question.
    def score(t, c):
        return 12*min(fields[t,c], 2) + 4*len(tokens(c) & asked) + int(c.casefold().endswith(('id','key','code','name')))
    remaining = sorted((t for t in names if t not in focus),
                       key=lambda t: -sum(sorted((score(t,c) for c in names[t]), reverse=True)[:4])
                                     -5*len(tokens(t) & asked))
    order = focus + remaining
    plan = [(t, sorted(names[t], key=lambda c: -score(t,c))[:WIDTH]) for t in order[:TABLES]]
    probes = sorted(dict.fromkeys(probes), key=lambda x: (
        -int(x[1].casefold() in question.casefold()),
        -int(x[1].isdigit() and len(x[1]) >= 3), -len(x[1])))[:LITERALS]
    joins = list(dict.fromkeys(joins))
    conditions = {f[0] for f, s in probes}
    joins.sort(key=lambda edge: -sum(k[0] in conditions for k in edge))
    return plan, probes, joins[:2]


def compare(col, s):
    v = literal(s)
    if s.isascii() and s.isdigit():
        return (f"(CAST({col} AS TEXT)={v} OR (CAST({col} AS TEXT) NOT GLOB '*[^0-9]*' "
                f"AND LENGTH({col})>0 AND LTRIM(CAST({col} AS TEXT),'0')=LTRIM({v},'0')))")
    match = f"CAST({col} AS TEXT)={v} COLLATE NOCASE"
    def normalized(z):
        return f"replace(replace(replace(lower({z}),' ',''),'-',''),'_','')"
    if len(s) >= 3:
        match += f' OR {normalized(col)}={normalized(v)}'
    if len(s) >= 5:
        match += f' OR instr(lower({col}),lower({v}))>0'
    return '(' + match + ')'


def request(item, paid):
    qs = [x['sql'] for x in paid['prefix']][::-1] + paid['raw']
    plan, tests, edges = targets(qs, schema_of(item['schema']), item['question'])
    parts = []
    for i, (t, cols) in enumerate(plan):
        expr = []
        for c in cols:
            v = quote(c)
            expr.append(f"CASE WHEN typeof({v})='blob' THEN '[blob]' WHEN typeof({v})='text' THEN substr({v},1,64) ELSE {v} END")
        parts.append(f"SELECT 'p',{i},json_array({','.join(expr)}) FROM "
                     f"(SELECT {','.join(map(quote,cols))} FROM {quote(t)} LIMIT {SAMPLE})")
    for i, ((t,c), s) in enumerate(tests):
        # Bounded representation search, including normalized forms. Prefer exact hits.
        parts.append(f"""SELECT 'v',{i},json_array(substr(CAST(v AS TEXT),1,96), n) FROM
         (SELECT v,COUNT(*) n FROM (SELECT {quote(c)} AS v FROM {quote(t)} LIMIT {SCAN})
          WHERE typeof(v)<>'blob' AND {compare('v',s)} GROUP BY v
          ORDER BY (CAST(v AS TEXT)={literal(s)}) DESC, n DESC, v LIMIT 6)""")
    paths = []
    for a, b in edges:
        test = next(((f,s) for f,s in tests if f[0] in (a[0], b[0])), None)
        if test and test[0][0] == b[0]:
            a,b = b,a
        source = f"SELECT {quote(a[1])} AS k"
        pred = ''
        if test:
            source += f", {quote(test[0][1])} AS v"
            pred = 'WHERE '+compare('v',test[1])
        source += f" FROM {quote(a[0])} LIMIT {SCAN}"
        # Group the destination first. The count of surviving source objects does not
        # conflate lost rows with fanout. Both sides explicitly bounded.
        parts.append(f"""SELECT 'j',{len(paths)},json_array(COUNT(*),COUNT(r.n),COALESCE(SUM(r.n),0)) FROM
          (SELECT k FROM ({source}) {pred} LIMIT {SAMPLE}) AS l LEFT JOIN
          (SELECT k, COUNT(*) n FROM (SELECT {quote(b[1])} k FROM {quote(b[0])} LIMIT {SCAN})
            GROUP BY k) AS r ON l.k=r.k""")
        paths.append((a,b,test))
    return ' UNION ALL '.join(parts), (plan, tests, paths)


def report(plan_data, rows, question):
    plan, tests, paths = plan_data
    samples = collections.defaultdict(list)
    for tag,i,packed in rows:
        samples[tag,i].append(json.loads(packed))
    detail = []
    for i, ((t,c), value) in enumerate(tests):
        hits = samples['v', i]
        detail.append(f"{t}.{c} near {value!r} -> {hits!r}")
    for i, (a,b,test) in enumerate(paths):
        vals = samples['j',i]
        if not vals:
            continue
        (src, surviving, joined), = vals
        condition = f" with {test[0][1]} near {test[1]!r}" if test else ''
        detail.append(f"{'.'.join(a)} to {'.'.join(b)}{condition}: {src} source rows, "
                      f"{surviving} with matches, {joined} inner join rows")
    profiles = []
    q = question.casefold()
    for i, (t,cols) in enumerate(plan):
        examples = samples['p',i]
        facts = []
        for key,vals in zip(cols,zip(*examples)):
            freq = collections.Counter(v for v in vals if v is not None)
            if not freq:
                facts.append(f"{key}=all NULL")
                continue
            common = [v for v,n in freq.most_common()]
            related = [v for v in common if isinstance(v,str) and 2 <= len(v) <= 48 and v.casefold() in q]
            limit = 7 if len(freq) <= 10 else 2
            picked = list(dict.fromkeys(related+common))[:limit]
            literals = ','.join(repr(x)[:48] for x in picked)
            facts.append(f"{key}={literals}" + (',NULL' if None in vals else ''))
        if facts:
            profiles.append(t + ' {' + '; '.join(facts) + '}')
    profile = (f'Column examples in up to {SAMPLE} rows per table (long text abbreviated). '
               'Strings are quoted.\n' + '\n'.join(profiles))[:5300]
    intro = (f"Checks over at most {SCAN} rows/table. Nearby stored forms with counts include "
             f"case, separator, substring or zero-padding variants. Join probes use up to {SAMPLE} "
             "source rows and only the stated filter, not the entire query. Absence can reflect sampling.\n")
    joint = (intro + '\n'.join(detail) + '\n' if detail else '') + profile
    return dict(profile=profile, joint=joint)
