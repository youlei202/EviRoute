"""Neutral dbt SELECT preflight. No Jinja execution. Emit project aggregates only."""

import json
import re
import threading
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

import duckdb
import sqlglot
import yaml
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope
from t73_catalog import BASE, CACHE, emit, require, valid
from t73_models import index, load_blob, summary

NAME = r"[a-zA-Z_][a-zA-Z_0-9]*"
ARG = rf"""['"]({NAME})['"]"""
REF = re.compile(r"ref\s*\(\s*" + ARG + r"\s*\)")
SOURCE = re.compile(r"source\s*\(\s*" + ARG + r"\s*,\s*" + ARG + r"\s*\)")
VOLATILE = re.compile(
    r"\b(current_timestamp|current_date|current_time|localtimestamp|now|today|random|uuid|gen_random_uuid|nextval|sample|tablesample|row_number|first_value|last_value|lag|lead|any_value|arg_min|arg_max|limit|offset)\b",
    re.IGNORECASE,
)
BLOCK = re.compile(
    r"\b(pragma|attach|install|copy|load|call|query_table|query|current_setting|read_blob|read_text|getenv|write_file|system|recursive|httpfs|glob|read_\w+|duckdb_\w+)\s*\(",
    re.IGNORECASE,
)


class Skip(Exception):
    pass


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def declarations(files):
    sources = defaultdict(set)
    errors = 0
    for path, oid in files.items():
        if not path.endswith((".yml", ".yaml")):
            continue
        try:
            doc = yaml.safe_load(load_blob(oid)) or {}
            for block in doc.get("sources") or []:
                src = block["name"]
                for table in block.get("tables", []):
                    name = table["name"]
                    sources[src, name].add(
                        (block.get("schema", src), table.get("identifier", name))
                    )
        except (yaml.YAMLError, TypeError, ValueError, AttributeError, KeyError):
            errors += 1
    return sources, errors


def resolve(source, tables):
    if len(source) != 1:
        raise Skip("undeclared_or_ambiguous_source")
    schema, name = next(iter(source))
    if not all(isinstance(x, str) and re.fullmatch(NAME, x) for x in (schema, name)):
        raise Skip("dynamic_source")
    matches = [
        t
        for t in tables
        if (t[0].lower(), t[1].lower()) == (schema.lower(), name.lower())
    ]
    if len(matches) != 1:
        raise Skip("missing_physical_source")
    return matches[0]


def render(text, sources, tables):
    dependencies = set()
    originals = set()

    def token(match):
        code = match[1].strip()
        if re.fullmatch(r"config\s*\(.*\)", code, re.DOTALL):
            if re.search(
                r"\b(incremental|pre_hook|post_hook|enabled|alias)\b",
                code,
                re.IGNORECASE,
            ):
                raise Skip("dynamic_template")
            return ""
        if ref := REF.fullmatch(code):
            name = ref[1]
            dependencies.add(name)
            return quote("t73_" + name)
        if source := SOURCE.fullmatch(code):
            table = resolve(sources[source.groups()], tables)
            originals.add(table)
            return ".".join(map(quote, table))
        raise Skip("dynamic_template")

    text = re.sub(r"\{#.*?#\}", "", text, flags=re.DOTALL)
    text = re.sub(r"\{\{(.*?)\}\}", token, text, flags=re.DOTALL).strip()
    if any(t in text for t in ("{{", "}}", "{%", "%}")):
        raise Skip("dynamic_template")
    if VOLATILE.search(text):
        raise Skip("clock_or_order_risk")
    if BLOCK.search(text):
        raise Skip("outside_select_subset")
    statements = sqlglot.parse(text, read="duckdb")
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise Skip("outside_select_subset")
    sql = statements[0]
    allowed = originals | {("", "t73_" + n) for n in dependencies}
    if not allowed:
        raise Skip("no_declared_input")
    bound = set()
    for scope in traverse_scope(sql):
        for source in scope.sources.values():
            if isinstance(source, exp.Table):
                pair = (source.db, source.name)
                if (
                    source.catalog
                    or pair not in allowed
                    or not isinstance(source.this, exp.Identifier)
                ):
                    raise Skip("other_input")
                bound.add(pair)
    if bound != allowed:
        raise Skip("other_input")
    return (
        text.rstrip().removesuffix(";"),
        dependencies,
        bool(sql.find(exp.Join) or sql.find(exp.Where) or sql.find(exp.Union)),
    )


def match_published(db, name, view, tables):
    possible = [t for t in tables if t[1].lower() == name.lower()]
    if len(possible) != 1:
        return "no_unique_output"
    published = ".".join(map(quote, possible[0]))
    left = "SELECT * FROM " + view
    right = "SELECT * FROM " + published

    def schema(select):
        return [(r[0], r[1]) for r in db.execute("DESCRIBE " + select).fetchall()]

    if schema(left) != schema(right):
        return "different_schema"
    delta = db.execute(
        f"SELECT count(*) FROM (({left} EXCEPT ALL {right}) UNION ALL ({right} EXCEPT ALL {left}))"
    ).fetchone()[0]
    return "equal_bag" if delta == 0 else "different_bag"


def trial(db, name, text, tables):
    stmts = db.extract_statements(text)
    if len(stmts) != 1 or stmts[0].type != duckdb.StatementType.SELECT:
        raise Skip("outside_select_subset")
    view = quote("t73_" + name)
    timer = threading.Timer(30, db.interrupt)
    timer.start()
    try:
        # Store complete results in TEMP to force projection evaluation.
        db.execute(f"CREATE TEMP TABLE {view} AS {text}")
        nonempty = db.execute(f"SELECT EXISTS (SELECT 1 FROM {view})").fetchone()[0]
        return nonempty, match_published(db, name, view, tables)
    finally:
        timer.cancel()
        timer.join()


def check_project(db, files, on_replay=None):
    tables = set(
        db.execute(
            "SELECT schema_name, table_name FROM duckdb_tables() WHERE NOT internal AND NOT temporary"
        ).fetchall()
    )
    sources, errors = declarations(files)
    names = Counter(Path(p).stem for p in files if p.endswith(".sql"))
    reject = Counter()
    waiting = {}
    for p, oid in files.items():
        if not p.endswith(".sql"):
            continue
        name = Path(p).stem
        if names[name] != 1 or not re.fullmatch(NAME, name):
            reject["ambiguous_name"] += 1
            continue
        try:
            waiting[name] = render(load_blob(oid).decode(), sources, tables)
        except Skip as error:
            reject[str(error)] += 1
        except (UnicodeError, sqlglot.errors.SqlglotError):
            reject["parse_error"] += 1
    passed = set()
    outputs = Counter()
    linked = 0
    structural = 0
    nonempty = 0
    while waiting:
        ready = [n for n, (_, deps, _) in waiting.items() if deps <= passed]
        if not ready:
            reject["dependency_not_replayed"] += len(waiting)
            break
        for name in sorted(ready):
            text, deps, operations = waiting.pop(name)
            try:
                rows, status = trial(db, name, text, tables)
            except Skip as error:
                reject[str(error)] += 1
                continue
            except duckdb.Error as error:
                reject[type(error).__name__] += 1
                continue
            passed.add(name)
            if rows and on_replay is not None:
                on_replay(db, name, text, "source", status)
            outputs[status] += 1
            linked += int(bool(deps))
            structural += int(operations and rows)
            nonempty += int(rows)
    require(
        sum(names.values()) == sum(reject.values()) + len(passed),
        "incomplete model census",
    )
    return {
        "sql": sum(names.values()),
        "yaml_errors": errors,
        "replayed": len(passed),
        "with_replayed_ref": linked,
        "nonempty": nonempty,
        "nonempty_join_filter_union": structural,
        "published": dict(outputs),
        "rejected": dict(reject),
        "replay_set_sha256": sha256(json.dumps(sorted(passed)).encode()).hexdigest(),
    }


def report(on_replay=None):
    require(
        duckdb.__version__ == "1.4.3"
        and sqlglot.__version__ == "30.40.0"
        and yaml.__version__ == "6.0.4",
        "version mismatch",
    )
    projects = index()
    require(
        summary(projects) == json.loads((BASE / "models.json").read_text()),
        "model content changed",
    )
    meta = json.loads((BASE / "catalog.json").read_text())
    physical = {k: v for src in meta.values() for k, v in src["databases"].items()}
    out = {}
    for name, files in sorted(projects.items()):
        path = CACHE / (name + ".duckdb")
        require(valid(path, physical[name]), "snapshot changed")
        config = {
            "threads": 1,
            "memory_limit": "2GB",
            "max_temp_directory_size": "0B",
            "enable_external_access": "false",
            "autoload_known_extensions": "false",
            "autoinstall_known_extensions": "false",
            "allow_community_extensions": "false",
        }
        with duckdb.connect(str(path), read_only=True, config=config) as db:
            out[name] = check_project(db, files, on_replay(name) if on_replay else None)
    return out


if __name__ == "__main__":
    emit(report())
