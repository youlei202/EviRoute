"""Rebuild only the two public editions. No completion client, answers or trial actions."""

from contextlib import contextmanager

import duckdb
import sqlglot
import step4_readonly as gateway
import t81
import t84
import t85
from pairing_preflight import ARMS, MODELS
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope
from step4_readonly import encode
from t6_freeze_access import Book, limits, require, wire_digest
from t73_catalog import CACHE, valid
from t73_replay import quote
from t83 import Trial


def flatten(tree):
    """Remove only main qualification on dbt physical leaves. Keep all aliases."""
    result = tree.copy()
    refs = set()
    for scope in traverse_scope(result):
        for t in scope.sources.values():
            if isinstance(t, exp.Table):
                require(not t.catalog and t.db in ("", "main"), "unsupported source")
                refs.add((t.db, t.name))
                t.set("db", None)
    return result, refs


def sources(db, chain, names):
    models = {"t73_" + names[k] for k in chain}
    tables = db.execute("""SELECT schema_name, table_name FROM duckdb_tables()
                            WHERE NOT internal AND NOT temporary""").fetchall()
    mapping = {}
    for tree in chain.values():
        _, refs = flatten(tree)
        for schema, table in sorted(refs):
            if not schema and table in models:
                continue
            # T7.3 t73_ references outside the chain are published materializations.
            require(schema or table.startswith("t73_"), "undeclared table")
            name = table if schema else table[4:]
            matches = [
                (s, t)
                for s, t in tables
                if t.lower() == name.lower() and (not schema or schema == s)
            ]
            require(len(matches) == 1, "missing or ambiguous input")
            alias = t81.name(table)
            require(
                alias not in models
                and mapping.setdefault(alias, matches[0]) == matches[0],
                "colliding flat names",
            )
    require(mapping, "no physical source")
    return dict(sorted(mapping.items()))


def same_bag(db, left, right):
    require(t84.schema(db, left) == t84.schema(db, right), "output schema mismatch")
    for a, b in [(left, right), (right, left)]:
        require(
            not db.execute(
                f"SELECT EXISTS (SELECT * FROM {a} EXCEPT ALL SELECT * FROM {b})"
            ).fetchone()[0],
            "changed output or multiplicity",
        )


@contextmanager
def visible(env, pin, mapping):
    """Trusted local staging. Attach the verified file read-only, copy, check, detach.
    Never used for inference or speed measurement. No user statements while attached.
    """
    path = CACHE / (env + ".duckdb")
    require(
        env in {"f1", "workday", "warehouse"} and valid(path, pin), "unverified asset"
    )
    cfg = {**t84.CFG, "python_enable_replacements": False}
    del cfg["enable_external_access"]
    with duckdb.connect(":memory:", config=cfg) as db:
        escaped = str(path).replace("'", "''")
        db.execute(f"ATTACH '{escaped}' AS pinned (READ_ONLY)")
        for alias, physical in mapping.items():
            src = "pinned." + ".".join(map(quote, physical))
            db.execute(f"CREATE TABLE {quote(alias)} AS SELECT * FROM {src}")
            same_bag(db, quote(alias), src)
        db.execute("DETACH pinned")
        db.execute("SET enable_external_access=false")
        db.execute("SET max_expression_depth=100")
        db.execute("SET lock_configuration=true")
        catalog = t81.catalog(db)
        require(
            set(catalog) == set(mapping)
            and not db.execute(
                "SELECT current_setting('enable_external_access')"
            ).fetchone()[0],
            "unexpected exposure",
        )
        yield db, catalog


def edition(db, chain, names, raw, key, edits, folder, catalog):
    """Check that the supplied views match the T8.4 materialization in each edition."""
    defs = {}
    for k, tree in chain.items():
        updated = t84.rewrite(tree, [path for owner, path in edits if owner == k])
        body, _ = flatten(sqlglot.parse_one(updated, read="duckdb"))
        defs[folder + "/t73_" + names[k]] = t84.sql(body)
    root = folder + "/t73_" + names[key]
    # Use the same dependency order as a fully read version, without invoking an agent.
    ordered = {}

    def walk(path):
        if path in ordered:
            return
        for ref in t85.references(defs[path]):
            if ref not in catalog:
                dep = folder + "/" + ref
                require(dep in defs, "unavailable dependency")
                walk(dep)
        ordered[path] = defs[path]

    walk(root)
    require(ordered.keys() == defs.keys(), "incomplete reference traversal")
    body = t85.expanded(ordered, root)
    target = quote("t73_" + names[key])
    t84.materialize(db, names, raw, chain, edits)
    try:
        # The original published inputs are pinned here. No access by a trial.
        same_bag(db, target, f"({body}) AS rendered")
        schema = [list(pair) for pair in t84.schema(db, target)]
    finally:
        for k in chain:
            db.execute("DROP TABLE temp." + quote("t73_" + names[k]))
    return root, defs, body, schema


def packet(pair, snapshot, catalog):
    (old, before, _, left), (new, after, _, right) = pair
    require(old != new and left and left == right, "mismatched pair")
    files = dict(
        sorted((path + ".sql", sql) for path, sql in {**before, **after}.items())
    )
    require(len(files) == len(before) + len(after), "duplicate file")
    request = {
        "task": f"Compare {old}.sql with {new}.sql. Report removed and added copies of complete rows.",
        "contract": "All files are SQL views scoped to their folder. Same snapshot, match columns by position including NULL and duplicates.",
        "version": wire_digest(encode([snapshot, files])),
        "output_schemas": {old: left, new: right},
        "catalog": catalog,
    }
    return request, files


def preflight(request, files, counters):
    """Count the initial messages without a server template, on identical inputs."""

    def maximum(text):
        return max(c(text) for c in counters)

    book = Book(files, counters)
    for indexed in (False, True):
        packet = request if indexed else {**request, "files": files}
        hashes = set()
        lengths = {m: {} for m in MODELS}
        for arm in ARMS:
            app = t85.Investigation(Trial(arm, None, book, maximum, packet))
            hashes.add(wire_digest(app.messages[1]["content"]))
            require(not app.trace and not app.access.events, "unexpected read")
            for model, count in zip(MODELS, counters, strict=True):
                lengths[model][arm] = count(encode(app.messages))
        require(len(hashes) == 1, "unequal visible inputs")
        if (
            max(max(x.values()) for x in lengths.values()) + limits["per_turn"]
            <= limits["context"]
        ):
            return {
                "mode": "index" if indexed else "full",
                "files": len(files),
                "pages": sum(f["pages"] for f in book.index),
                "initial_sha256": hashes.pop(),
                "initial_json_tokens": lengths,
            }
    raise ValueError("oversize public packet")


def binding(db, catalog, pair):
    """Only parse/validate and bind the common replay. Never run its count query."""
    sql = t85.comparison(pair[0][2], pair[1][2])
    try:
        gateway._statement(db, set(catalog), sql)
    except gateway._Rejected as e:
        return str(e)
    require(
        [x[0] for x in t84.schema(db, f"({sql}) AS replay")] == ["removed", "added"],
        "binding mismatch",
    )
    return "bound"
