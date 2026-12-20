"""Count dependencies in the pinned T7.3 candidate subgraph, without executing models.

Only the DuckDB table catalogue is queried. Components and sinks are review
units within this subset. Neither establishes actual pipelines or independence.
"""

import json
from collections import Counter, defaultdict
from graphlib import TopologicalSorter
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple

import duckdb
import sqlglot
import yaml
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope
from t73_catalog import BASE, CACHE, emit, require, valid
from t73_models import index, load_blob, summary
from t73_replay import declarations, render


def digest(values):
    return sha256(json.dumps(values).encode()).hexdigest()


class Inputs(NamedTuple):
    declared: set[tuple[str, str]]
    fixed: set[tuple[str, str]]
    parents: set[str]


def bind(text, sources, tables, mode, ids, screened):
    query, refs, structural = render(text, sources, tables)
    require(structural == screened, "operator screen changed")
    declared = {
        (relation.db, relation.name)
        for scope in traverse_scope(sqlglot.parse_one(query, read="duckdb"))
        for relation in scope.sources.values()
        if isinstance(relation, exp.Table) and relation.db
    }
    if mode == "source":
        require(refs <= ids.keys(), "missing recomputed parent")
        return Inputs(declared, set(), {ids[r] for r in refs})

    require(mode == "boundary" and refs, "missing fixed boundary")
    fixed = set()
    for ref in refs:
        matches = {t for t in tables if t[1].lower() == ref.lower()}
        require(len(matches) == 1, "ambiguous or absent fixed input")
        require(ref.lower() not in {n.lower() for n in ids}, "overlapping boundary")
        fixed.update(matches)
    return Inputs(declared, fixed, set())


def components(graph):
    # Physical tables are (schema, name) tuples. Model IDs are strings.
    adjacent = defaultdict(set)
    for model, inputs in graph.items():
        for item in inputs.declared | inputs.fixed | inputs.parents:
            adjacent[model].add(item)
            adjacent[item].add(model)
    remaining = set(graph)
    while remaining:
        pending = {remaining.pop()}
        seen = set()
        while pending:
            current = pending.pop()
            seen.add(current)
            pending.update(adjacent[current] - seen)
        members = seen & graph.keys()
        remaining -= members
        yield members


def describe(graph, screened):
    parents = set().union(*(row.parents for row in graph.values()))
    require(parents <= graph.keys() and screened <= graph.keys(), "orphan model")
    order = TopologicalSorter({k: row.parents for k, row in graph.items()})
    depth = {}
    for key in order.static_order():
        row = graph[key]
        require(any(row), "missing inputs")
        depth[key] = 1 + max((depth[r] for r in row.parents), default=0)
    terminals = graph.keys() - parents
    declared = set().union(*(row.declared for row in graph.values()))
    fixed = set().union(*(row.fixed for row in graph.values()))
    groups = {}
    for members in components(graph):
        groups[digest(sorted(members))] = {
            "members": sorted(members),
            "terminals": len(members & terminals),
            "screened": len(members & screened),
        }
    counts = {
        "models": len(graph),
        "declared_source_tables": len(declared),
        "fixed_intermediate_tables": len(fixed),
        "distinct_physical_inputs": len(declared | fixed),
        "model_edges": sum(len(row.parents) for row in graph.values()),
        "referenced_models": len(parents),
        "terminal_models": len(terminals),
        "screened_models": len(screened),
        "screened_terminals": len(screened & terminals),
        "components": len(groups),
        "screened_components": sum(g["screened"] > 0 for g in groups.values()),
    }
    return {"counts": counts, "max_model_depth": max(depth.values()), "groups": groups}


def project(name, files, pin, roster):
    repo, commit, db = pin
    path = CACHE / (name + ".duckdb")
    require(valid(path, db), "snapshot mismatch")
    config = {
        "threads": 1,
        "enable_external_access": "false",
        "autoload_known_extensions": "false",
        "autoinstall_known_extensions": "false",
        "allow_community_extensions": "false",
    }
    with duckdb.connect(str(path), read_only=True, config=config) as conn:
        tables = set(
            conn.execute(
                "SELECT schema_name, table_name FROM duckdb_tables() "
                "WHERE NOT internal AND NOT temporary"
            ).fetchall()
        )
    sources, errors = declarations(files)
    require(not errors, "invalid declarations")
    selected = {}
    ids = {}
    for p, oid in files.items():
        key = digest([repo, commit, db["sha256"], name, p, oid])
        if key in roster:
            selected[key] = oid
            ids[Path(p).stem] = key
    require(
        selected.keys() == roster.keys() and len(ids) == len(roster), "roster drift"
    )
    graph = {}
    for key, row in roster.items():
        (mode,) = row["modes"]
        graph[key] = bind(
            load_blob(selected[key]).decode(),
            sources,
            tables,
            mode,
            ids,
            row["relational_screen"],
        )
    return describe(
        graph, {key for key, row in roster.items() if row["relational_screen"]}
    )


def report():
    require(
        (duckdb.__version__, sqlglot.__version__, yaml.__version__)
        == ("1.4.3", "30.40.0", "6.0.4"),
        "version mismatch",
    )
    pins = json.loads((BASE / "checks.json").read_text())["sha256"]

    def read(name):
        data = (BASE / (name + ".json")).read_bytes()
        require(sha256(data).hexdigest() == pins[name], "input changed")
        return json.loads(data)

    files = index()
    require(summary(files) == read("models"), "model content changed")
    snapshots = {
        n: (repo, src["commit"], db)
        for repo, src in read("catalog").items()
        for n, db in src["databases"].items()
    }
    roster = defaultdict(dict)
    for key, row in read("candidates")["models"].items():
        roster[row["environment"]][key] = row
    results = {}
    totals = Counter()
    for name, entries in sorted(roster.items()):
        results[name] = project(name, files[name], snapshots[name], entries)
        totals.update(results[name]["counts"])
    return {
        "scope": "Candidate subgraphs only. Inputs deduplicated within environments. "
        "Components and terminals do not establish pipelines or independent projects.",
        "candidates_sha256": pins["candidates"],
        "totals": dict(totals),
        "environments": results,
    }


if __name__ == "__main__":
    emit(report())
