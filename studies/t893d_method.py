"""Fixed-request v1.1-rc method lock. No case registry, evaluator or transport.

The host supplies a trusted, pre-bound report and its single declared upstream
contract on an immutable snapshot containing only the visible input relations.
The SQL plan comparison and the model-facing investigation are separate. This
module never opens a dataset, contacts an endpoint or signs an evaluation.
"""

import argparse
import json
import sys
from dataclasses import dataclass
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from threading import Timer
from time import perf_counter_ns

import duckdb
import t893c as base
from pairing_preflight import ARMS, MODELS, SEEDS, TOKENIZER_HASH
from sqlglot.errors import SqlglotError
from step4_model_inventory import MODELS as REVISIONS
from step4_readonly import encode
from step4_tool_smoke import PROFILES
from t6_freeze_access import limits, require
from t73_catalog import ROOT
from t81 import name
from t83_single import TEXT, obj, unique
from t893b import attest, compile_audit
from t893c_method import VERSION, Unsupported, _Meter, explore

LOCK = ROOT / "results/studies/t893d/method.json"
PLANS = {"C": "row", "D": "group", "replay": "replay"}
SECONDS = 5
# Same semantics for all arms, including the distinction between two namespaces.
TASK = """Audit the supplied DuckDB 1.4.3 report. Its declared upstream business key was certified unique and non-null. Each upstream key must occur exactly once. The report preserves that key. Evaluate the unmodified report (variant 0) and each individual INNER to LEFT or LEFT to INNER switch in the report join block, numbering positive variants by join position in written order. Keep everything else unchanged. Only listed tables are available. CTEs are local to the report.
For EVERY variant determine missing and extra copies. For a key appearing m times add max(1-m,0) missing and max(m-1,0) extra. Include keys missing altogether. Collect (variant, missing, extra) or equivalent evidence sufficient to derive both totals for every version. Cite all the necessary results. You may combine multiple successful calls.
Call the tool before submitting. Use only observed evidence. A variant passes if both totals are zero. Submit {"submit":{"decision":...,"valid":[...],"citations":[...]}}. Use keep if 0 passes, else change if any single switch passes, else none. Use unknown if evidence is insufficient. In valid list ALL passing positive variant numbers even when keeping the report. Never include 0. In citations list tool call IDs starting at 1. Variant numbers identify switches. Tool IDs identify observations. No duplicate IDs. One JSON action per turn. Retry errors if needed. Submit when evidence is sufficient. At most 9 turns, 8 paid reads, 100 rows and 2048 tokens per result."""
SELECT = """Use {"explore":{"target":"..."}} with the exact supplied target reference. Its unique upstream and key are bound automatically. The tool computes (variant, missing, extra) for the current report and all individual switches. Each successful request costs two reads including a fresh roster check. Only explore and submit are available."""


@dataclass(frozen=True)
class Request:
    target: str
    text: str
    roster: str
    keys: tuple[str, ...]

    def __post_init__(self):
        require(type(self.target) is str and self.target.strip(), "missing target")
        require(type(self.text) is str and self.text.strip(), "missing SQL")
        require(
            type(self.roster) is str and self.roster.strip(),
            "expected a unique declared roster",
        )
        name(self.roster)
        require(
            type(self.keys) in (tuple, list) and self.keys,
            "ordered business key required",
        )
        require(len(set(map(name, self.keys))) == len(self.keys), "duplicate key")
        object.__setattr__(self, "keys", tuple(self.keys))


def _replay(db, q):
    """Direct replay uses real report copies. No factored-count path or type probes."""
    meter = _Meter(db)
    try:
        a = compile_audit(q.text, q.roster, q.keys)
        meter.stage = "certification"
        n = attest(meter, a.source, a.keys)
        meter.stage = "evidence"
        receipt = a.execute(meter, "replay", n)
        return {
            "plan": "replay",
            "sql": meter.query,
            "accesses": meter.accesses,
            "size": n,
            "receipt": receipt,
            "labels": a.labels,
            "rows": [[i, *receipt[k]["after"]] for i, k in enumerate(a.labels)],
        }
    except (duckdb.Error, SqlglotError) as e:
        raise Unsupported(type(e).__name__, meter.accesses) from None
    except ValueError as e:
        raise Unsupported(str(e), meter.accesses) from None


def plan(db, request, arm):
    """Host-only fixed-request plans, including the non-agent replay control."""
    require(arm in PLANS, "unknown plan")
    started = perf_counter_ns()
    timer = Timer(SECONDS, db.interrupt)
    db.execute("BEGIN TRANSACTION READ ONLY")
    try:
        timer.start()
        if arm == "replay":
            result = _replay(db, request)
        else:
            binding = {
                "target": request.target,
                "roster": request.roster,
                "keys": list(request.keys),
            }
            result = explore(
                db,
                binding,
                target=request.target,
                text=request.text,
                roster=request.roster,
                keys=request.keys,
                arm=arm,
            )
        encode(result["rows"])
    finally:
        timer.cancel()
        timer.join()
        db.rollback()
    return {**result, "db_ns": perf_counter_ns() - started}


def system(arm):
    require(arm in ARMS, "unknown arm")
    parts = [TASK, base.SQL if arm in ("A", "B") else SELECT]
    if arm == "B":
        parts.append(base.STRONG)
    return "\n".join(parts)


def schema(arm, phase):
    require(arm in ARMS and phase in ("first", "next", "last"), "bad tool phase")
    submit = base.schema(arm, True)
    if phase == "last":
        return submit
    tool = obj(sql=TEXT) if arm in ("A", "B") else obj(explore=obj(target=TEXT))
    return tool if phase == "first" else {"anyOf": [tool, submit]}


def visible(db, request):
    """Common setup on a dedicated immutable DB. No counts are disclosed."""
    info = base.public(db, request)
    require(
        request.roster.lower() in {k.lower() for k in info["tables"]}, "missing roster"
    )
    attest(db, request.roster, request.keys)
    return {**info, "target": request.target}


def _action(answer, arm, phase):
    try:
        action = json.loads(answer, object_pairs_hook=unique)
    except (TypeError, ValueError):
        return None
    if type(action) is not dict or len(action) != 1:
        return None
    if "submit" in action:
        sub = action["submit"]
        if (
            phase == "first"
            or type(sub) is not dict
            or sub.keys() != {"decision", "valid", "citations"}
            or sub["decision"] not in ("keep", "change", "none", "unknown")
            or any(
                type(sub[f]) is not list or any(type(i) is not int for i in sub[f])
                for f in ("valid", "citations")
            )
        ):
            return None
        # Values (including wrong/dangling references) remain ungraded.
        return action
    if phase == "last":
        return None
    if arm in ("A", "B"):
        return action if type(action.get("sql")) is str else None
    return action if type(action.get("explore")) is dict else None


def investigate(db, request, *, arm, model, seed, slot, call, count):
    """Run one isolated host-supplied callback. count is the pinned base.setup() counter.

    The callback accepts T8.9.3c message packets and returns a metered receipt.
    Only the visible request and clipped observations are transmitted. The caller
    owns the fresh slot, the fixed snapshot, the full wall timer and failure log.
    """
    require(
        arm in ARMS and model in MODELS and type(seed) is int and seed in SEEDS,
        "protocol",
    )
    require(type(slot) is str and slot.strip(), "missing independent trial ID")
    started = perf_counter_ns()
    info = visible(db, request)
    # DuckDB identifiers are case-insensitive. Preserve the visible schema
    # spelling but use the lowercase names expected by the read-only guard.
    guard_info = {**info, "tables": {k.lower() for k in info["tables"]}}
    setup_ns = perf_counter_ns() - started
    messages = [
        {"role": "system", "content": system(arm)},
        {"role": "user", "content": encode(info)},
    ]
    remaining = limits["generated"]
    reads = limits["tools"]
    need = 1 if arm in ("A", "B") else 2
    steps = []
    ident = 0
    for i in range(limits["model_calls"]):
        if not remaining:
            break
        last = i + 1 == limits["model_calls"] or reads < need
        if last and not ident:
            break
        phase = "last" if last else ("first" if not ident else "next")
        body = {
            **PROFILES[model.lower()],
            "model": model,
            "messages": list(messages),
            "seed": seed,
            "max_tokens": min(remaining, limits["per_turn"]),
            "structured_outputs": {"json": schema(arm, phase)},
        }
        packet = {"slot": f"t893d-{slot}-{model}-{arm}-{seed}-{i}", "body": body}
        address = base.digest(packet)
        result = call(packet)
        require(result["address"] == address, "reply belongs to another request")
        p, n, total = (
            result["usage"][k]
            for k in ("prompt_tokens", "completion_tokens", "total_tokens")
        )
        budget = min(body["max_tokens"], limits["context"] - result["count"])
        require(
            all(type(x) is int for x in (p, n, total, result["limit"], result["count"]))
            and 0 < result["count"] < limits["context"]
            and result["limit"] == budget
            and p > 0
            and p + n == total
            and 0 <= n <= budget
            and p + result["limit"] <= limits["context"],
            "invalid usage",
        )
        remaining -= n
        content = result["content"] if result["finish"] == "stop" else None
        action = _action(content, arm, phase)
        step = {"action": action, "model": result}
        steps.append(step)
        if action and "submit" in action:
            break
        if action:
            ident += 1
            bound = action
            if arm in ("C", "D"):
                ref = action["explore"]
                # Never accept a model-supplied roster, plan or raw SQL.
                bound = {
                    "explore": {
                        "target": request.target,
                        "roster": request.roster,
                        "keys": list(request.keys),
                    }
                    if ref == {"target": request.target}
                    else {}
                }
            step.update(
                id=ident, **base.execute(db, request, guard_info, arm, bound, count)
            )
            reads -= step["paid"]
            require(reads >= 0, "access budget")
            note = {"id": ident, "result": step["reply"]}
        else:
            note = {
                "error": "Invalid or truncated action. Return one concise JSON action."
            }
        note.update(reads_left=reads, turns_left=limits["model_calls"] - i - 1)
        if reads < need or i + 2 == limits["model_calls"]:
            note["instruction"] = "Submit now."
        messages.extend(
            [
                {"role": "assistant", "content": content or "{}"},
                {"role": "user", "content": encode(note)},
            ]
        )
    return {
        "slot": slot,
        "model": model,
        "arm": arm,
        "seed": seed,
        "input_sha256": base.digest(info),
        "setup_ns": setup_ns,
        "setup_reads": 1,
        "steps": steps,
        "paid": limits["tools"] - reads,
        "generated": limits["generated"] - remaining,
    }


def manifest():
    names = (
        "t893d_method.py",
        "t893c.py",
        "t893c_method.py",
        "t893c_decision.py",
        "t893c_infer.py",
        "t893b.py",
        "t893b_model.py",
        "t893b_inputs.py",
        "t73_catalog.py",
        "t73_replay.py",
        "t81.py",
        "t83_single.py",
        "t83_dev.py",
        "step4_readonly.py",
        "step4_tool_smoke.py",
        "step4_model_inventory.py",
        "pairing_preflight.py",
        "t6_freeze_access.py",
        "t6_freeze_values.py",
        "t74.md",
        "t74_evidence.md",
    )
    sources = {
        "studies/" + s: sha256(Path(__file__).with_name(s).read_bytes()).hexdigest()
        for s in names
    }
    models = {}
    for m in MODELS:
        (repo,) = (repo for repo in REVISIONS if repo.endswith("/" + m))
        models[repo] = {
            "revision": REVISIONS[repo][0],
            "profile": PROFILES[m.lower()],
            "tokenizer_sha256": TOKENIZER_HASH[m],
        }
    return {
        "method": VERSION,
        "scope": "fixed_request_method_only",
        "official_evaluation_authorized": False,
        "sources": sources,
        "models": models,
        "seeds": list(SEEDS),
        "limits": {**limits, "sql_seconds": SECONDS},
        "packages": {
            k: version(k) for k in ("duckdb", "sqlglot", "tokenizers", "pyyaml")
        },
        "python": list(sys.version_info[:2]),
        "fixed_plans": PLANS,
        "prompts": {a: system(a) for a in ARMS},
        "schemas": {
            a: {s: schema(a, s) for s in ("first", "next", "last")} for a in ARMS
        },
        "inputs": "One independently declared roster and ordered key for one report on an immutable, binary-collation, deterministic DuckDB snapshot.",
        "sql_scope": "One independent INNER/LEFT join block with one ordinary equality on like types per branch. Preserved unique non-null upstream keys, no downstream row filtering or collapse.",
        "cost": "Common roster certification once per investigation. SQL attempts cost one read. C/D charge certification and evidence separately, at least one on rejection. Metadata separate.",
        "submission": "Agent only for every arm. Equivalent evidence reviewed independently. Automatic decisions secondary only. Never trust arbitrary SQL by shape.",
        "comparisons": "B versus C for evidence and submitted decisions. C, D and direct replay for matched fixed requests. No online-selection or autonomous-discovery inference.",
    }


def check(create=False):
    data = (
        json.dumps(manifest(), sort_keys=True, indent=2, allow_nan=False).encode()
        + b"\n"
    )
    if create:
        LOCK.parent.mkdir(parents=True, exist_ok=True)
        with LOCK.open("xb") as f:
            f.write(data)
    require(LOCK.read_bytes() == data, "method lock mismatch")
    return sha256(data).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--create", action="store_true")
    print(VERSION, check(parser.parse_args().create))
