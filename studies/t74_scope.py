"""Qualification clues plus boolean checks on declared published output keys."""

import json
import re
from collections import Counter, defaultdict
from graphlib import TopologicalSorter
from hashlib import sha256
from pathlib import Path

import duckdb
import sqlglot
import t73_panel
import t73_structure
import yaml
from sqlglot import exp
from sqlglot.optimizer.scope import Scope, build_scope
from t73_catalog import BASE, CACHE, emit, require
from t73_models import index, load_blob
from t73_replay import NAME, declarations, quote, render

OWID = re.compile(r"owid|our[\W_]*world[\W_]*in[\W_]*data", re.IGNORECASE)
GRAIN = re.compile(
    r"\b(grain|primary key|one (row|record|entry) (per|for each)|unique (key|id|identifier))\b",
    re.IGNORECASE,
)
SITES = ("where_bound", "inner_equi", "left_equi", "where_exists")


def tests(spec):
    names = set()
    for field in ("tests", "data_tests"):
        for x in spec.get(field) or []:
            names.update([x] if isinstance(x, str) else x.keys())
    return {x.rsplit(".", 1)[-1] for x in names}


def documentation(specs):
    flags = set()
    if not specs:
        return []
    if len(specs) != 1:
        return ["ambiguous_yaml"]
    spec = specs[0]
    flags.add("model_yaml")
    for item in [spec, *(spec.get("columns") or [])]:
        description = str(item.get("description") or "").strip()
        if description:
            flags.add("model_description" if item is spec else "column_description")
            if GRAIN.search(description):
                flags.add("grain_words")
        names = tests(item)
        if names:
            flags.add("test")
        if "unique" in names:
            flags.add("unique_test")
        if "not_null" in names:
            flags.add("not_null_test")
        if "unique_combination_of_columns" in names:
            flags.add("combination_test")
        if names & {"equality", "equal_rowcount", "fewer_rows_than"}:
            flags.add("comparison_test")
            flags.update(names & {"equality", "equal_rowcount", "fewer_rows_than"})
        if any(c.get("type") == "primary_key" for c in item.get("constraints") or []):
            flags.add("primary_constraint")
    return sorted(flags)


def args_for(spec, name):
    for field in ("tests", "data_tests"):
        for test in spec.get(field) or []:
            if isinstance(test, str):
                test = {test: {}}
            if isinstance(test, dict) and name in test and len(test) == 1:
                value = test[name]
                if value is None:
                    value = {}
                if isinstance(value, dict) and set(value) == {"arguments"}:
                    value = value["arguments"]
                yield value


def compound(spec):
    configs = list(args_for(spec, "dbt_utils.unique_combination_of_columns"))
    if len(configs) != 1 or not isinstance(configs[0], dict):
        return None
    config = configs[0]
    cols = config.get("combination_of_columns")
    if (
        set(config) - {"combination_of_columns", "quote_columns"}
        or not isinstance(config.get("quote_columns", False), bool)
        or not isinstance(cols, list)
        or not cols
        or not all(isinstance(c, str) and re.fullmatch(NAME, c) for c in cols)
        or len({c.lower() for c in cols}) != len(cols)
    ):
        return None
    columns = defaultdict(list)
    for col in spec.get("columns") or []:
        columns[col["name"].lower()].append(col)
    covered = True
    for c in cols:
        declarations = columns[c.lower()]
        if len(declarations) > 1:
            return None
        covered &= bool(declarations) and any(
            args == {}
            for test in ("not_null", "dbt.not_null")
            for args in args_for(declarations[0], test)
        )
    return cols, covered


def compound_audit(db, name, tables, specs, published):
    unverified = {"state": "unverified"}
    if len(specs) != 1 or not published:
        return unverified
    declared = compound(specs[0])
    matches = [pair for pair in tables if pair[1].lower() == name.lower()]
    if not declared or len(matches) != 1:
        return unverified
    cols, covered = declared
    if len(cols) == 1:
        return {"state": "single_member"}
    relation = ".".join(map(quote, matches[0]))
    grouped = ", ".join(map(quote, cols))
    nulls = " OR ".join(f"{quote(c)} IS NULL" for c in cols)
    try:
        unique, nonnull = db.execute(
            f"SELECT NOT EXISTS (SELECT 1 FROM {relation} GROUP BY {grouped} HAVING count(*) > 1), "
            f"NOT EXISTS (SELECT 1 FROM {relation} WHERE {nulls})"
        ).fetchone()
    except duckdb.Error:
        return unverified
    return {
        "state": "failed"
        if not (unique and nonnull)
        else ("pass" if covered else "incomplete_declarations"),
        "all_members_not_null_declared": covered,
        "unique_on_snapshot": unique,
        "non_null_on_snapshot": nonnull,
    }


def regular_join(node):
    if (
        node.method
        or node.side not in ("", "LEFT")
        or node.kind not in ("", "INNER", "OUTER")
    ):
        return False
    if node.args.get("using"):
        return True
    right = node.this.alias_or_name.lower()
    condition = node.args.get("on")
    if not right or condition is None:
        return False
    condition = condition.unnest()
    clauses = condition.flatten() if isinstance(condition, exp.And) else [condition]
    for cond in clauses:
        if not isinstance(cond, exp.EQ):
            return False
        if not all(
            isinstance(c, exp.Column) and c.table for c in (cond.left, cond.right)
        ):
            return False
        sides = {cond.left.table.lower(), cond.right.table.lower()}
        if len(sides) != 2 or right not in sides:
            return False
    return True


def live_scopes(root):
    """Follow actually referenced CTEs and other syntactic inputs, once each."""
    seen, pending = set(), [root]
    while pending:
        scope = pending.pop()
        if scope in seen:
            continue
        seen.add(scope)
        yield scope
        pending.extend(scope.subquery_scopes)
        pending.extend(scope.set_operation_scopes)
        pending.extend(
            src for _, src in scope.selected_sources.values() if isinstance(src, Scope)
        )


def operations(query):
    counts, refs = Counter(), set()
    for scope in live_scopes(build_scope(sqlglot.parse_one(query, read="duckdb"))):
        for _, src in scope.selected_sources.values():
            if (
                isinstance(src, exp.Table)
                and not src.db
                and src.name.startswith("t73_")
            ):
                refs.add(src.name[4:])
        for x in scope.walk():
            if isinstance(x, exp.Join):
                if regular_join(x):
                    counts["left_equi" if x.side else "inner_equi"] += 1
                else:
                    counts["other_join"] += 1
            elif isinstance(x, exp.Where):
                counts["where"] += 1
                for pred in x.walk(prune=lambda n: isinstance(n, exp.Query)):
                    if isinstance(
                        pred, (exp.LT, exp.LTE, exp.GT, exp.GTE)
                    ) and pred.find(exp.Column):
                        counts["where_bound"] += 1
                    elif isinstance(pred, exp.Exists):
                        counts["where_exists"] += 1
            elif isinstance(x, exp.SetOperation):
                counts[
                    "union_all"
                    if isinstance(x, exp.Union) and not x.args.get("distinct")
                    else "other_set"
                ] += 1
            elif isinstance(x, (exp.Window, exp.Group, exp.Distinct, exp.Count)):
                counts[x.key] += 1
            elif isinstance(x, exp.AggFunc):
                counts["other_aggregate"] += 1
    return counts, refs


def project(env, files, pin, group, aliases, matching_digest):
    repo, commit, db_hash = pin
    model_map = {}
    specs = defaultdict(list)
    for path, oid in files.items():
        if path.endswith(".sql"):
            key = t73_structure.digest([repo, commit, db_hash, env, path, oid])
            if key in group:
                model_map[Path(path).stem] = key, oid
        elif path.endswith((".yml", ".yaml")):
            data = yaml.safe_load(load_blob(oid)) or {}
            for spec in data.get("models") or []:
                specs[spec["name"]].append(spec)
    require(len(model_map) == len(group), "roster drift")
    sources, errors = declarations(files)
    require(not errors, "invalid source declaration")
    published = sorted(
        oid for key, oid in model_map.values() if group[key]["replay"] == ["boundary"]
    )
    require(
        t73_structure.digest(published) == matching_digest, "published outputs drift"
    )
    checks = {}
    with duckdb.connect(
        str(CACHE / (env + ".duckdb")),
        read_only=True,
        config={
            "enable_external_access": "false",
            "autoload_known_extensions": "false",
            "autoinstall_known_extensions": "false",
            "allow_community_extensions": "false",
        },
    ) as db:
        tables = set(
            db.execute(
                "SELECT schema_name, table_name FROM duckdb_tables() WHERE NOT internal AND NOT temporary"
            ).fetchall()
        )
        for name, (key, _) in model_map.items():
            if "combination_test" in documentation(specs[name]):
                checks[key] = compound_audit(
                    db, name, tables, specs[name], group[key]["replay"] == ["boundary"]
                )
    models, parents, local = {}, {}, {}
    for name, (key, oid) in model_map.items():
        entry = group[key]
        text = load_blob(oid).decode()
        query, deps, _ = render(text, sources, tables)
        local[key], visible = operations(query)
        require(visible <= deps, "unknown dependency")
        fixed = entry["replay"] == ["boundary"]
        parents[key] = set() if fixed else {model_map[d][0] for d in visible}
        models[key] = {
            "environment": env,
            "component": entry["component"],
            "panel": entry["panel"],
            "followup": bool(entry["followup_on_single"]),
            "scope": entry["replay"][0],
            "reference": "same_bag_published" if fixed else "recomputed_only",
            "pending_source_overlap": entry["pending_source_overlap"],
            "owid_text": bool(OWID.search(text) or OWID.search(query)),
            "duplicate_blob_other_env": len(aliases[oid]) > 1,
            "documentation": documentation(specs[name]),
            "compound": checks.get(key, {"state": "no_test"}),
            "operators": dict(local[key]),
            "local_sites": sum(local[key][s] for s in SITES),
            "fixed_references": len(visible) if fixed else 0,
        }
    return lineage(models, parents, local)


def lineage(rows, parents, local):
    ancestors = {}
    downstream = Counter(d for refs in parents.values() for d in refs)
    for key in TopologicalSorter(parents).static_order():
        chain = {key}.union(*(ancestors[d] for d in parents[key]))
        ancestors[key] = chain
        sites = {s: sum(local[k][s] for k in chain) for s in SITES}
        rows[key].update(
            reachable_upstream=len(chain) - 1,
            downstream_within_candidates=downstream[key],
            reachable_owid_text=any(rows[k]["owid_text"] for k in chain),
            reachable_sites=sum(sites.values()),
            site_types={s: n for s, n in sites.items() if n},
        )
    return rows


def summarize(rows):
    return {
        "models": len(rows),
        "components": len({r["component"] for r in rows}),
        "from_source": sum(r["scope"] == "source" for r in rows),
        "published_matches": sum(r["reference"] == "same_bag_published" for r in rows),
        "groups_with_any_site": len(
            {r["component"] for r in rows if r["reachable_sites"]}
        ),
        "groups_with_two_sites": len(
            {r["component"] for r in rows if r["reachable_sites"] >= 2}
        ),
        "with_local_site": sum(r["local_sites"] > 0 for r in rows),
        "with_any_site": sum(r["reachable_sites"] > 0 for r in rows),
        "with_two_sites": sum(r["reachable_sites"] >= 2 for r in rows),
        "with_owid_signal": sum(r["reachable_owid_text"] for r in rows),
        "with_same_blob_other_env": sum(r["duplicate_blob_other_env"] for r in rows),
        "pending_source_overlap": sum(r["pending_source_overlap"] for r in rows),
        "with_single_key_check": sum(r["single_key_check"] for r in rows),
        "compound_states": dict(Counter(r["compound"]["state"] for r in rows)),
        "models_by_documentation": dict(
            Counter(t for r in rows for t in r["documentation"])
        ),
        "models_by_local_operator": dict(
            Counter(t for r in rows for t in r["operators"])
        ),
        "models_by_reachable_site": dict(
            Counter(t for r in rows for t in r["site_types"])
        ),
    }


def report():
    def read(name):
        return json.loads((BASE / (name + ".json")).read_text())

    require(t73_structure.report() == read("structure"), "dependency audit drift")
    panel = t73_panel.report()
    require(panel == read("panel"), "panel drift")
    pins = {
        n: (repo, b["commit"], v["sha256"])
        for repo, b in read("catalog").items()
        for n, v in b["databases"].items()
    }
    files = index()
    aliases = defaultdict(set)
    for env, items in files.items():
        for path, oid in items.items():
            if path.endswith(".sql"):
                aliases[oid].add(env)
    require(
        sha256((BASE / "boundary.json").read_bytes()).hexdigest()
        == read("checks")["sha256"]["boundary"],
        "boundary pin drift",
    )
    matching = read("boundary")["published_boundary"]
    ledger = panel["models"]
    rows = {}
    for env in sorted(panel["by_environment"]):
        group = {k: r for k, r in ledger.items() if r["environment"] == env}
        rows.update(
            project(
                env,
                files[env],
                pins[env],
                group,
                aliases,
                matching[env]["matched_sha256"],
            )
        )
    require(rows.keys() == ledger.keys(), "missing models")
    for k, spec in read("candidates")["models"].items():
        rows[k]["single_key_check"] = spec["single_key_check"]
    all_rows = list(rows.values())
    cohorts = {
        tag: [r for r in all_rows if r["panel"] == tag]
        for tag in ("audit", "structural", "simple_control")
    }
    cohorts.update(all=all_rows, followup=[r for r in all_rows if r["followup"]])
    priority = {}
    for row in cohorts["followup"]:
        group = row["component"]
        same = [r for r in cohorts["structural"] if r["component"] == group]
        priority[group] = {
            "environment": row["environment"],
            "priority": summarize(same),
            "followup": summarize([row]),
        }
    require(
        len(priority)
        == len(cohorts["followup"])
        == panel["totals"]["structural_components"],
        "followup coverage",
    )
    return {
        "scope": "Structural clues and explicit composite constraints only. Business goals, valid changes, actual outcomes, access and independent pipelines unverified.",
        "panel_sha256": sha256((BASE / "panel.json").read_bytes()).hexdigest(),
        "admitted_tasks": 0,
        "cohorts": {k: summarize(group) for k, group in cohorts.items()},
        "priority_components": priority,
        "models": rows,
    }


if __name__ == "__main__":
    try:
        emit(report())
    except (
        duckdb.Error,
        sqlglot.errors.SqlglotError,
        yaml.YAMLError,
        ValueError,
        KeyError,
        TypeError,
    ) as error:
        # Parser and database exception messages can contain SQL and columns.
        raise SystemExit(f"Scope audit aborted ({type(error).__name__})") from None
