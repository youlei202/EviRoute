"""Offline qualification of public snapshots only. No access to agent or benchmark tasks."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

import duckdb
import field_trade
import sqlglot
import t74_scope
import yaml
from sqlglot import exp
from sqlglot.optimizer.scope import build_scope
from t73_boundary import resolve
from t73_catalog import BASE, CACHE, emit, require, valid
from t73_models import index, load_blob
from t73_replay import REF, SOURCE, declarations, quote, render
from t73_structure import digest

OUT = BASE.parent / "t84"
CFG = {
    "threads": 1,
    "memory_limit": "3GB",
    "enable_external_access": "false",
    "autoload_known_extensions": "false",
    "autoinstall_known_extensions": "false",
    "allow_community_extensions": "false",
    "max_temp_directory_size": "0B",
}


def fingerprint(value):
    return sha256(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def sql(node):
    return node.sql(dialect="duckdb", comments=False, pretty=False)


def position(node):
    path = []
    while node.parent is not None:
        if node.index is not None:
            path.append(node.index)
        path.append(node.arg_key)
        node = node.parent
    return list(reversed(path))


def toggle(join):
    require(t74_scope.regular_join(join), "unsupported join")
    if join.side == "LEFT":
        join.set("side", None)
        join.set("kind", "INNER")
    else:
        join.set("side", "LEFT")
        join.set("kind", None)


def choices(root, chain):
    edits = {}
    for key, tree in chain.items():
        for scope in t74_scope.live_scopes(build_scope(tree)):
            for node in scope.walk():
                if not isinstance(node, exp.Join) or not t74_scope.regular_join(node):
                    continue
                new = node.copy()
                toggle(new)
                path = position(node)
                signature = fingerprint(
                    [root, key, path, "是否保留未匹配行", sql(node), sql(new)]
                )
                edits[signature] = (key, path)
    return dict(sorted(edits.items()))


def rewrite(tree, paths):
    tree = tree.copy()
    seen = set()
    for node in list(tree.find_all(exp.Join)):
        path = position(node)
        if path in paths:
            toggle(node)
            seen.add(tuple(path))
    require(len(seen) == len(paths), "unbound or repeated site")
    return sql(tree)


def public_sources(files):
    specs = {}
    texts = {}
    for p, oid in files.items():
        if p.endswith(".sql"):
            texts[Path(p).stem] = load_blob(oid).decode()
        elif p.endswith((".yml", ".yaml")):
            for spec in (yaml.safe_load(load_blob(oid)) or {}).get("models") or []:
                specs[spec["name"]] = spec
    return texts, specs


def provenance(name, texts, specs):
    pending = [name]
    seen = set()
    sources = set()
    missing = set()
    owid = False
    while pending:
        n = pending.pop()
        if n in seen:
            continue
        seen.add(n)
        if n not in texts:
            missing.add(n)
            continue
        s = texts[n]
        owid |= bool(t74_scope.OWID.search(s + " " + str(specs.get(n, {}))))
        pending.extend(REF.findall(s))
        sources.update(SOURCE.findall(s))
    return {
        "owid_mention": owid,
        "owid_source": any(t74_scope.OWID.search(t) for _, t in sources),
        "unresolved_refs": len(missing),
        "raw_sources": len(sources),
    }


def northwind(db):
    # Read only the development archive's checked INSERT projections. No external scripts.
    out = {}
    for table, cols, types, q in [
        (
            "orders",
            (0, 3),
            ("INTEGER", "DATE"),
            "SELECT id, strptime(order_date, '%m/%d/%Y %H:%M:%S')::DATE FROM main.orders",
        ),
        (
            "order_details",
            (0, 1, 2, 3, 4),
            ("INTEGER", "INTEGER", "REAL", "DOUBLE", "REAL"),
            "SELECT order_id, product_id, unit_price::REAL,quantity::DOUBLE,discount::REAL FROM main.order_details",
        ),
    ]:
        rows = list(field_trade._rows(table))
        require(
            len(rows) == {"orders": 830, "order_details": 2155}[table],
            "bad development data",
        )
        params = [[r[i] for r in rows] for i in cols]
        db.execute(
            "CREATE OR REPLACE TEMP TABLE previous AS SELECT "
            + ",".join(f"unnest(?)::{t} AS c{i}" for i, t in enumerate(types)),
            params,
        )
        a, b, c = db.execute(f"""WITH candidate AS ({q})
          SELECT EXISTS(SELECT * FROM candidate INTERSECT ALL SELECT * FROM previous),
          EXISTS(SELECT * FROM candidate EXCEPT ALL SELECT * FROM previous),
          EXISTS(SELECT * FROM previous EXCEPT ALL SELECT * FROM candidate)""").fetchone()
        out[table] = {"intersection": a, "same": not (b or c)}
    return out


def roster(db, root, source, columns):
    def select(name):
        rows = db.execute(
            "SELECT schema_name,table_name FROM duckdb_tables() WHERE NOT internal AND NOT temporary AND lower(table_name)=lower(?)",
            [name],
        ).fetchall()
        require(len(rows) == 1, "ambiguous table")
        return (
            "SELECT "
            + ",".join(map(quote, columns))
            + " FROM "
            + ".".join(map(quote, rows[0]))
        )

    a, b = map(select, (root, source))
    nulls = " OR ".join(quote(c) + " IS NULL" for c in columns)

    def valid_key(q):
        return db.execute(f"""SELECT EXISTS({q}) AND NOT EXISTS({q} WHERE {nulls})
            AND NOT EXISTS({q} GROUP BY ALL HAVING count(*)>1)""").fetchone()[0]

    return {
        "output_key": valid_key(a),
        "input_key": valid_key(b),
        "equal_bag": db.execute(
            f"SELECT NOT EXISTS({a} EXCEPT ALL {b}) AND NOT EXISTS({b} EXCEPT ALL {a})"
        ).fetchone()[0],
    }


def connect(env, pin):
    path = CACHE / (env + ".duckdb")
    require(valid(path, pin), "public snapshot drift")
    return duckdb.connect(str(path), read_only=True, config=CFG)


def project(db, env, pin, entries, files):
    texts, specs = public_sources(files)
    names = {
        digest([*pin, env, p, oid]): Path(p).stem
        for p, oid in files.items()
        if p.endswith(".sql")
    }
    ids = {names[k]: k for k in entries}
    sources, errors = declarations(files)
    require(not errors and len(ids) == len(entries), "source mismatch")
    tables = set(
        db.execute(
            "SELECT schema_name,table_name FROM duckdb_tables() WHERE NOT internal AND NOT temporary"
        ).fetchall()
    )
    raw = {}
    trees = {}
    parents = {}
    records = {}
    for k, r in entries.items():
        n = names[k]
        q, refs, _ = render(texts[n], sources, tables)
        raw[k] = q
        trees[k] = sqlglot.parse_one(q, read="duckdb")
        if r["scope"] == "boundary":
            for ref in sorted(refs):
                resolve(db, ref, tables)
            parents[k] = []
        else:
            parents[k] = [ids[x] for x in sorted(refs)]
        records[k] = {
            "env": env,
            "component": r["component"],
            "panel": r["panel"],
            "followup": r["followup"],
            "documented": "model_description" in r["documentation"],
            "source_review": provenance(n, texts, specs),
            "business_signed": False,
        }
        if env == "warehouse":
            if n == "fct_example_scope2_emissions":
                records[k]["membership"] = roster(
                    db, n, "example_scope2_sites", ["site_id"]
                )
            if n == "fct_retail_order_line":
                records[k]["membership"] = roster(
                    db, n, "stg_retail_lines", ["invoice", "line_number"]
                )

    def ordered(key, acc):
        if key in acc:
            return
        for parent in parents[key]:
            ordered(parent, acc)
        acc[key] = trees[key]

    jobs = {}
    for k, r in entries.items():
        if r["panel"] == "audit":
            continue
        chain = {}
        ordered(k, chain)
        require(len(chain) == 1 + r["reachable_upstream"], "dependency mismatch")
        options = choices(k, chain)
        require(len(options) == r["reachable_sites"], "candidate mismatch")
        selected = list(options)[:2] if r["panel"] == "structural" else []
        records[k].update(
            {
                "legal_positions": len(options),
                "ordered_digest": fingerprint(list(options)),
                "selected": selected,
            }
        )
        jobs[k] = (chain, [options[h] for h in selected])
    return records, jobs, names, raw


def prepare(execute=False):
    require(
        duckdb.__version__ == "1.4.3"
        and sqlglot.__version__ == "30.40.0"
        and yaml.__version__ == "6.0.4",
        "engine version",
    )
    prior = json.loads((BASE.parent / "t74/scope.json").read_text())
    require(prior == t74_scope.report(), "panel drift")
    cat = json.loads((BASE / "catalog.json").read_text())
    pins = {
        e: (repo, b["commit"], v)
        for repo, b in cat.items()
        for e, v in b["databases"].items()
    }
    rows = {}
    projects = index()
    results = Counter()
    north = {}
    models = prior["models"]
    if execute:
        locked = json.loads((OUT / "plan.json").read_text())
    for env in sorted({r["environment"] for r in models.values()}):
        repo, commit, snapshot = pins[env]
        entries = {k: r for k, r in models.items() if r["environment"] == env}
        with connect(env, snapshot) as db:
            records, jobs, names, raw = project(
                db, env, (repo, commit, snapshot["sha256"]), entries, projects[env]
            )
            if env == "analytics_engineering":
                north = northwind(db)
            rows.update(records)
            if execute:
                require(
                    all(locked["models"][k] == v for k, v in records.items()),
                    "selection changed",
                )
                for k, (chain, selected) in jobs.items():
                    evaluate(db, names, raw, chain, k, selected, results)
    plan = {
        "models": rows,
        "northwind": north,
        "protocol_sha256": sha256(
            Path(__file__).with_name("t84_design.md").read_bytes()
        ).hexdigest(),
        "business_signed": 0,
        "followup_signed": 0,
        "official_runs": 0,
    }
    if execute:
        require(plan == locked, "changed inputs")
        return {
            "plan_sha256": sha256((OUT / "plan.json").read_bytes()).hexdigest(),
            "replay": dict(results),
        }
    return plan


def materialize(db, names, raw, chain, edits, original=False):
    for key, tree in chain.items():
        name = quote("t73_" + names[key])
        rewritten = (
            raw[key] if original else rewrite(tree, [p for k, p in edits if k == key])
        )
        stmt = db.extract_statements(rewritten)
        require(
            len(stmt) == 1 and stmt[0].type == duckdb.StatementType.SELECT,
            "not a single query",
        )
        db.execute(f"CREATE OR REPLACE TEMP TABLE {name} AS {rewritten}")


def schema(db, table):
    return [row[:2] for row in db.execute("DESCRIBE SELECT * FROM " + table).fetchall()]


def compare(db, left, right):
    """Compare every full-row multiplicity by two routes, including NULLs."""
    columns = schema(db, left)
    require(columns == schema(db, right), "schema mismatch")
    require(
        all(n.lower() != "__delta84" for n, _ in columns), "reserved field collision"
    )
    # Split large inputs into the same disjoint sets. Hash collisions stay
    # in the same bucket and exact comparison still uses the complete row.
    n = max(
        db.execute("SELECT count(*) FROM " + t).fetchone()[0] for t in (left, right)
    )
    parts = 1 + n // 150000
    cols = ",".join(quote(c[0]) for c in columns)
    removed = added = False
    for i in range(parts):
        pred = f"WHERE hash({cols}) % {parts} = {i}" if parts > 1 else ""
        same, loss, gain = db.execute(f"""
          WITH l AS (SELECT * FROM {left} {pred}), r AS (SELECT * FROM {right} {pred}),
          diff AS (
            SELECT *, -1 AS __delta84 FROM (SELECT * FROM l EXCEPT ALL SELECT * FROM r)
            UNION ALL
            SELECT *, 1 AS __delta84 FROM (SELECT * FROM r EXCEPT ALL SELECT * FROM l)
          ),
          signed AS (
            SELECT *, -1 AS __delta84 FROM l UNION ALL SELECT *, 1 AS __delta84 FROM r
          ),
          counted AS (
            SELECT {cols}, sum(__delta84) AS __delta84 FROM signed GROUP BY ALL HAVING sum(__delta84)<>0
          ),
          direct AS (
            SELECT {cols}, sum(__delta84) AS __delta84 FROM diff GROUP BY ALL
          )
          SELECT NOT EXISTS(SELECT * FROM direct EXCEPT ALL SELECT * FROM counted)
             AND NOT EXISTS(SELECT * FROM counted EXCEPT ALL SELECT * FROM direct),
             EXISTS(SELECT * FROM diff WHERE __delta84<0), EXISTS(SELECT * FROM diff WHERE __delta84>0)
        """).fetchone()
        require(same, "multiplicity mismatch")
        removed |= loss
        added |= gain
    if removed and added:
        return "both"
    return "removed" if removed else "added" if added else "unchanged"


def evaluate(db, names, raw, chain, root, selected, results):
    target = quote("t73_" + names[root])
    for j, label in enumerate(("original", "single", "double")):
        if j > len(selected):
            continue
        try:
            if not j:
                materialize(db, names, raw, chain, [], original=True)
                db.execute(
                    f"CREATE OR REPLACE TEMP TABLE __base84 AS SELECT * FROM {target}"
                )
            materialize(db, names, raw, chain, selected[:j])
            state = compare(db, "__base84", target)
            if j == 0:
                require(state == "unchanged", "canonical replay differs")
        except (duckdb.Error, ValueError, sqlglot.errors.SqlglotError) as error:
            results[label + "." + type(error).__name__] += 1
            if not j:
                for idx in range(1, len(selected) + 1):
                    results[
                        ("single" if idx == 1 else "double") + ".baseline_failed"
                    ] += 1
                break
        else:
            results[label + "." + state] += 1
    db.execute("DROP TABLE IF EXISTS temp.__base84")
    for k in chain:
        db.execute("DROP TABLE IF EXISTS temp." + quote("t73_" + names[k]))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["plan", "replay"])
    args = p.parse_args()
    if args.action == "replay":
        require(
            prepare() == json.loads((OUT / "plan.json").read_text()),
            "preflight changed",
        )
    emit(prepare(args.action == "replay"))
