"""T8.8 qualification of preselected public snapshots. Emit commitments, not answers."""

import json
from collections import Counter
from pathlib import Path

import duckdb
import sqlglot
import t81
import t84
import t85_freeze
import t88_inputs as inputs
from t73_catalog import BASE, emit, require
from t73_models import index, load_blob, summary
from t83_audit import CACHE as TOKENIZERS
from t83_dev import counters
from t87_run import LOCK

PLAN = "64bb8fc6335af7d1b7650b87bdfdd91a5c48a701c37307bc8f7ef5179dfaac76"
RETAIL = "fct_retail_order_line"
SITES = "fct_example_scope2_emissions"
SPECS = {
    RETAIL: ("stg_retail_lines", ["invoice", "line_number"], "published_input"),
    SITES: ("example_scope2_sites", ["site_id"], "invented_sites"),
}
TEXT = {
    "marts/retail/_retail.yml": (
        "The fact must not lose or gain a line against staging.",
        "ref('stg_retail_lines')",
        "`fct_retail_order_line` keeps every line.",
    ),
    "marts/retail/_retail_metrics.yml": ("One row per invoice line,",),
    "staging/_staging.yml": (
        "UCI Online Retail II order lines",
        "Adds no rows and removes none",
    ),
    "marts/compliance/_compliance.yml": (
        "The twelve sites are invented",
        "Grain: one row per site.",
    ),
    "marts/compliance/fct_example_scope2_emissions.sql": (
        "not vanish and shrink the group total",
    ),
}


def business(db, files, names, records):
    """Check the pinned text behind the human interpretation, not just YAML tests."""
    evidence = {}
    for path, quotes in TEXT.items():
        text = load_blob(files[path]).decode()
        require(all(q in text for q in quotes), "contract text drift")
        evidence[path] = files[path]
    result = {}
    for name, (source, cols, kind) in SPECS.items():
        (k,) = [k for k in records if names[k] == name]
        checks = t84.roster(db, name, source, cols)
        require(
            checks == records[k]["membership"] and all(checks.values()),
            "reference not verified",
        )
        (schema,) = db.execute(
            "SELECT schema_name FROM duckdb_tables() WHERE NOT internal AND NOT temporary AND table_name=?",
            [source],
        ).fetchone()
        physical = f"{t84.quote(schema)}.{t84.quote(source)}"
        types = dict(t84.schema(db, physical))
        key_types = [types[c] for c in cols]
        n = db.execute(f"SELECT count(*) FROM {physical}").fetchone()[0]
        result[k] = {
            "kind": kind,
            "key_columns": len(cols),
            "key_types": key_types,
            "single_integer_key": len(key_types) == 1 and key_types[0] in t81.INTEGERS,
            "reference_size": n,
            "membership": checks,
            "business_signed": False,
            "identified_operation": False,
        }
    return {"source_blobs": evidence, "rosters": result}


def inspect(root, job, data, counts, pin, env):
    db, names, raw = data
    chain, edits = job
    base = {
        "component": pin["component"],
        "env": env,
        "snapshot_sha256": pin["snapshot"]["sha256"],
    }
    mapping = inputs.sources(db, chain, names)
    base["physical_tables"] = len(mapping)
    base["physical_map_sha256"] = t84.fingerprint(mapping)
    with inputs.visible(env, pin["snapshot"], mapping) as (flat, catalog):
        old = inputs.edition(db, chain, names, raw, root, [], "a", catalog)
        for j in range(1, len(edits) + 1):
            try:
                new = inputs.edition(
                    db, chain, names, raw, root, edits[:j], "b", catalog
                )
                pair = old, new
                prompt, files = inputs.packet(pair, base["snapshot_sha256"], catalog)
                layout = inputs.preflight(prompt, files, counts)
                gate = inputs.binding(flat, catalog, pair)
                yield j, {**base, **layout, "common_replay": gate, "input": "checked"}
            except (ValueError, duckdb.Error, sqlglot.errors.SqlglotError) as exc:
                yield j, {**base, "input": "failed", "reason": type(exc).__name__}


def summarize(rows):
    counts = Counter()
    environments = Counter()
    versions = Counter()
    modelset = set()
    for row in rows.values():
        counts[row.get("common_replay", "input_failed")] += 1
        environments[row["env"]] += 1
        versions[row["edits"]] += 1
        modelset.add(row["model"])
    return {
        "conditions": len(rows),
        "models": len(modelset),
        "components": len({r["component"] for r in rows.values()}),
        "env": dict(environments),
        "versions": dict(versions),
        "common_replay": dict(counts),
        "input": dict(Counter(r["input"] for r in rows.values())),
        "modes": dict(Counter(r["mode"] for r in rows.values() if "mode" in r)),
        "peak_json_tokens": max(
            (
                v
                for r in rows.values()
                for group in r.get("initial_json_tokens", {}).values()
                for v in group.values()
            ),
            default=None,
        ),
    }


def run():
    require(
        t85_freeze.canonical() == t85_freeze.LOCK.read_bytes()
        and t85_freeze.sha(t85_freeze.LOCK) == LOCK,
        "method changed",
    )
    plan_file = t84.OUT / "plan.json"
    require(t85_freeze.sha(plan_file) == PLAN, "wrong input plan")
    plan = json.loads(plan_file.read_bytes())
    require(plan == t84.prepare(), "changed panel or version selection")
    catalog = json.loads((BASE / "catalog.json").read_text())
    pins = {
        env: (repo, meta["commit"], snapshot)
        for repo, meta in catalog.items()
        for env, snapshot in meta["databases"].items()
    }
    projects = index()
    require(
        summary(projects) == json.loads((BASE / "models.json").read_bytes()),
        "source index changed",
    )
    prior = json.loads((BASE.parent / "t74/scope.json").read_bytes())["models"]
    stage = json.loads((BASE.parent / "t74/stage_audit.json").read_bytes())["models"]
    counts = counters(TOKENIZERS)
    registry = {}
    conditions = {}
    rules = {}
    for model, r in plan["models"].items():
        registry[model] = {k: r[k] for k in ("env", "component", "panel", "followup")}
        registry[model].update(
            changes=len(r.get("selected", [])),
            same_normalized_other_env=stage[model]["same_normalized_other_env"],
            pending_source_overlap=stage[model]["pending_source_overlap"],
            owid_source=r["source_review"]["owid_source"],
        )
    for env in sorted({r["env"] for r in registry.values() if r["changes"]}):
        repo, commit, snapshot = pins[env]
        entries = {k: r for k, r in prior.items() if r["environment"] == env}
        with t84.connect(env, snapshot) as db:
            records, jobs, names, raw = t84.project(
                db, env, (repo, commit, snapshot["sha256"]), entries, projects[env]
            )
            require(
                all(plan["models"][k] == r for k, r in records.items()), "model drift"
            )
            if env == "warehouse":
                rules = business(db, projects[env], names, records)
            for root, (chain, edits) in jobs.items():
                if not edits:
                    continue
                pin = {"snapshot": snapshot, "component": records[root]["component"]}
                rows = {}
                try:
                    rows.update(
                        inspect(
                            root, (chain, edits), (db, names, raw), counts, pin, env
                        )
                    )
                except (ValueError, duckdb.Error, sqlglot.errors.SqlglotError) as exc:
                    for j in range(1, len(edits) + 1):
                        rows.setdefault(
                            j,
                            {
                                "env": env,
                                "component": pin["component"],
                                "input": "failed",
                                "reason": type(exc).__name__,
                            },
                        )
                require(
                    sorted(rows) == list(range(1, len(edits) + 1)), "missing version"
                )
                for j, row in rows.items():
                    key = t84.fingerprint([PLAN, root, records[root]["selected"][:j]])
                    require(key not in conditions, "duplicate identity")
                    conditions[key] = {"model": root, "edits": j, **row}
    totals = summarize(conditions)
    require(
        len(registry) == 61
        and totals["conditions"] == 25
        and totals["models"] == 14
        and totals["components"] == 6
        and totals["versions"] == {1: 14, 2: 11},
        "cohort mismatch",
    )
    return {
        "design_sha256": t85_freeze.sha(Path(__file__).with_name("t88_design.md")),
        "method_sha256": LOCK,
        "stage_audit_sha256": t85_freeze.sha(BASE.parent / "t74/stage_audit.json"),
        "selection_sha256": PLAN,
        "candidates": registry,
        "contracts": rules,
        "versions": conditions,
        "summary": totals,
        "model_calls": 0,
        "formal_runs": 0,
        "official_evaluation_authorized": False,
    }


if __name__ == "__main__":
    emit(run())
