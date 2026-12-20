"""S3: compare the frozen logical expressions offline. No database connection."""
import argparse
import csv
import hashlib
import io
import json
import platform
from collections import Counter
from pathlib import Path

import sqlglot
from sqlglot import exp

BASE = Path("results/studies")
DESIGN, ORIGINAL = BASE / "phase5_design", BASE / "phase5_rq2"
S2, OUT = (BASE / f"rq_supplement_v1_s{i}" for i in (2, 3))


def require(ok, what):
    if not ok:
        raise ValueError(what)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def frozen(folder, name):
    file = folder / name
    hashes = {line.split()[1]: line.split()[0]
              for line in (folder / "SHA256SUMS").read_text().splitlines()}
    data = file.read_bytes()
    require(digest(data) == hashes[str(file)], file)
    return data.decode()


def parse(sql):
    return sqlglot.parse_one(sql, read="duckdb")


def render(node):
    return node.sql(dialect="duckdb")


def shape(node, kind, *allowed):
    require(isinstance(node, kind), render(node))
    for key, value in node.args.items():
        require(not value or key in allowed, (key, render(node)))


def source(q):
    return q.args["from_"].this


def arms(q):
    if isinstance(q, exp.Union):
        shape(q, exp.Union, "this", "expression")
        require(q.args["distinct"] is False, "expected UNION ALL")
        return arms(q.this) + arms(q.expression)
    shape(q, exp.Select, "expressions", "from_")
    return [q]


def replay_modes(sql):
    """Check the original plus the ordered, one-join-at-a-time flips."""
    modes, skeletons = [], set()
    for j, q in enumerate(arms(parse(sql))):
        require(render(q.expressions[0]) == f"{j} AS candidate", "Replay tag")
        counts = source(q).this
        require(len(list(counts.find_all(exp.Count))) >= 2 and
                isinstance(counts.expressions[1].unalias().this, exp.Distinct), "Replay counts")
        report = source(counts).this
        bits = []
        for join in report.find_all(exp.Join):
            require((join.side, join.kind) in {("LEFT", ""), ("", "INNER")}, "join type")
            bits.append(int(join.side == "LEFT"))
            join.set("side", None)
            join.set("kind", "INNER")
        modes.append(bits)
        skeletons.add(render(report))
    require(len(skeletons) == 1 and len(modes) == len(modes[0]) + 1, "Replay versions")
    for j, flags in enumerate(modes[1:]):
        require(flags == [v ^ int(i == j) for i, v in enumerate(modes[0])], "flip order")
    return modes


def core(ctes, body, factors, aggregates):
    return dict(ctes=ctes, common_input=render(body.select("1", append=False)),
                multiplicity=factors, scalar_outputs=aggregates)


def fuse_preagg(sql):
    """Derive a wide scalar core without reading Row or using its aliases."""
    root = parse(sql)
    ctes = render(root.args.pop("with_"))
    inputs, factors, aggs = [], [], []
    for j, arm in enumerate(arms(root)):
        tag, missing, extra = arm.expressions
        require(render(tag) == f"{j} AS candidate" and
                [missing.alias, extra.alias] == ["missing", "extra"], "Preagg output order")
        body = source(arm).this
        shape(body, exp.Select, "expressions", "from_", "joins")
        m, = body.expressions
        require(m.alias == "m", "missing multiplicity")
        factors.append(render(m.unalias()))
        inputs.append(body)
        for agg in (missing, extra):
            expr = agg.unalias()
            require([render(c) for c in expr.find_all(exp.Column)] == ["m"] and
                    len(list(expr.find_all(exp.Sum))) == 1, "expected scalar SUM over m")
            aggs.append(render(expr.transform(
                lambda t: exp.column(f"m{j}") if isinstance(t, exp.Column) else t)))
    require(len({render(q.select("1", append=False)) for q in inputs}) == 1,
            "branches do not share a single input")
    return core(ctes, inputs[0], factors, aggs)


def normalize_row(sql):
    """Undo only the frozen Row projection, name changes and copies=1."""
    q = parse(sql)
    shape(q, exp.Select, "expressions", "from_", "with_")
    ctes = q.args["with_"]
    evidence = ctes.expressions.pop()
    require(render(source(q)) == evidence.alias == "__ev_evidence", "Row input")
    body = evidence.this
    shape(body, exp.Select, "expressions", "from_", "joins")
    star, *fields = body.expressions
    require(render(star) == "a.*" and source(body).alias == "a", "Row projection")
    proj = source(body).this
    shape(proj, exp.Select, "expressions", "from_")
    *cols, weight = proj.expressions
    require(render(weight) == "1 AS copies", "non-unit weight")
    rename = {}
    for i, col in enumerate(cols):
        require(col.alias == f"p{i}" and isinstance(col.unalias(), exp.Column), "projection")
        rename["a." + col.alias] = exp.column(col.unalias().this.copy(), table="s")
    body.set("from_", exp.From(this=exp.alias_(source(proj).copy(), "s", table=True)))
    for join in body.args["joins"]:
        on = join.args["on"]
        join.set("on", on.transform(lambda t: rename.get(render(t), t).copy()
                                    if isinstance(t, exp.Column) else t))
    require(all(f.alias == f"m{i}" for i, f in enumerate(fields)), "Row version order")

    def unit(t):
        if isinstance(t, exp.Mul) and render(t.expression) == "copies":
            return t.this.copy()
        if isinstance(t, exp.Column) and render(t) == "copies":
            return exp.Literal.number(1)
        return t

    return core(render(ctes), body, [render(f.unalias()) for f in fields],
                [render(e.transform(unit)) for e in q.expressions])


def operators(nodes):
    for node in nodes:
        yield node["name"]
        yield from operators(node["children"])


def analyze(r):
    state = r["state"]
    raw = json.loads(frozen(ORIGINAL, f"{state}.plans.json"))
    s2 = json.loads(frozen(S2, f"plans/{r['request']}-{state}.json"))
    derived = fuse_preagg(raw["preagg"]["sql"])
    modes = replay_modes(raw["replay"]["sql"])
    for j, bits in enumerate(modes):
        factor = " * ".join(f"coalesce(r{i}.n,{v})" for i, v in enumerate(bits))
        require(derived["multiplicity"][j] == render(parse(factor)), "wrong join defaults")
        expected = [f"coalesce(sum(if(m{j}=0,1,0)),0)",
                    f"coalesce(sum(greatest(m{j}-1,0)),0)"]
        require(derived["scalar_outputs"][2*j:2*j+2] == list(map(render, map(parse, expected))),
                "metric definitions")
    require(len(derived["multiplicity"]) == len(modes), "version count")
    row = normalize_row(raw["row"]["sql"])
    for key, value in derived.items():
        require(value == row[key], (state, key, value, row[key]))
    result = {k: r[k] for k in ("panel", "state", "request", "pipeline")}
    result.update(versions=len(modes), flips=len(modes)-1, equal=True)
    for label, obj in [("preagg_fused", derived), ("row", row)]:
        result[label+"_sha256"] = digest(json.dumps(obj, sort_keys=True).encode())
    plans = {name: raw[name]["physical"] for name in ("replay", "preagg", "row")}
    plans.update(s2["physical"])
    for name, nodes in plans.items():
        counts = Counter(operators(nodes))
        for op in ("HASH_JOIN", "UNGROUPED_AGGREGATE", "CTE_SCAN"):
            result[f"{name}_{op.lower()}"] = counts[op]
    return result, dict(derived, modes=["".join("L" if b else "I" for b in m) for m in modes])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--create", action="store_true", help="write new files exclusively")
    args = parser.parse_args()
    require(sqlglot.__version__ == "30.40.0", "use sqlglot 30.40.0")
    env = dict(python=platform.python_version(), sqlglot=sqlglot.__version__,
               verifier_sha256=digest(Path(__file__).read_bytes()))
    require(json.loads((OUT / "environment.json").read_text()) == env, "environment or code")
    rows, cores = [], {}
    for r in csv.DictReader(io.StringIO(frozen(DESIGN, "inputs.csv"))):
        record, cores[r["state"]] = analyze(r)
        rows.append(record)
    require(len(cores) == len(rows) == 23, "expected 23 distinct states")
    buf = io.StringIO()
    writer = csv.DictWriter(buf, rows[0].keys(), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    for name, content in [("states.csv", buf.getvalue()),
                          ("cores.json", json.dumps(cores, indent=2, sort_keys=True)+"\n")]:
        if args.create:
            with (OUT / name).open("x") as f:
                f.write(content)
        else:
            require((OUT / name).read_bytes() == content.encode(), name)
    print(len(rows), "states,", sum(r["versions"] for r in rows), "versions matched")


if __name__ == "__main__":
    main()
