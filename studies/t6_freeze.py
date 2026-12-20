"""Evaluator-only metadata checks. No task loader, model client or launch command."""

import json
from collections import Counter
from hashlib import sha256
from itertools import product
from pathlib import Path

import pairing_preflight as intake
from step4_model_inventory import MODELS as REVISIONS
from step4_tool_smoke import PROFILES
from t6_freeze_access import (
    bounded,
    limits,
    require,
    valid_digest,
    validate_events,
)

ARMS = intake.ARMS
MODELS = intake.MODELS
SEEDS = intake.SEEDS
INTAKE_SHA = "780d597217894cbea0b250c3c4250c55f69abca8987c14448555937bc5029c86"
ARTIFACTS = (
    "method",
    "runner",
    "scorer",
    "comparators",
    "decision_rules",
    "runtime",
    "replay",
    "privacy",
    "blind_review",
)
FILES = (
    "pilot_rubric.py",
    "step4_readonly.py",
    "step4_model_inventory.py",
    "step4_tool_smoke.py",
    "pairing_preflight.py",
    "t6_freeze.py",
    "t6_freeze_access.py",
    "t6_freeze_values.py",
    "check_t6_freeze.py",
)


def digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    ).hexdigest()


def exact(value, fields):
    require(
        type(value) is dict and value.keys() == set(fields),
        "unexpected or missing metadata",
    )


def prepare():
    """Verify the public, anonymous preflight and pin planned slots."""
    require(intake.sha(intake.OUTPUT) == INTAKE_SHA, "changed preflight")
    public = json.loads(intake.OUTPUT.read_text())
    intake.verify(public)
    subjects = {}
    for r in public["rows"]:
        require(
            r["read_verified"]
            and r["source_verified"]
            and r["isolation"]
            and r["cost_scope"] == "snapshot_only"
            and valid_digest(r["review_scope"]),
            "unverified intake",
        )
        require(
            set(r["issues"]) <= {"dialect", "tool", "context", "multi_sql"},
            "unresolved intake change",
        )
        subjects[r["id"]] = {
            "source": r["group"],
            "scope": r["review_scope"],
            "initial": r["initial_sha256"],
            "snapshot": r["snapshot_sha256"],
            "issues": r["issues"],
        }
    require(len(subjects) == 18, "wrong cohort")
    models = {
        m: {
            "revision": next(v[0] for k, v in REVISIONS.items() if k.endswith("/" + m)),
            "profile": PROFILES[m.lower()],
            "tokenizer": intake.TOKENIZER_HASH[m],
        }
        for m in MODELS
    }
    return {
        "intake": INTAKE_SHA,
        "limits": limits,
        "cases": subjects,
        "models": models,
        "arms": list(ARMS),
        "seeds": list(SEEDS),
        "code": {name: intake.sha(Path(__file__).with_name(name)) for name in FILES},
    }


def slots(plan):
    return [
        {"case": c, "model": m, "arm": a, "seed": s}
        for c, m, a, s in product(plan["cases"], MODELS, ARMS, SEEDS)
    ]


def skeleton(plan):
    """All null entries are unresolved, never filled by preflight."""
    cases = {}
    for key, row in plan["cases"].items():
        index = "context" in row["issues"]
        cases[key] = {
            "mode": "index" if index else "full",
            "scope": row["scope"],
            "packet": None if index else row["initial"],
            "recheck": None,
            "isolation_verified": False,
            "page_max": dict.fromkeys(MODELS) if index else None,
            "first_tokens": {m: dict.fromkeys(ARMS) for m in MODELS},
        }
    return {
        "plan": digest(plan),
        "cases": cases,
        "prompts": dict.fromkeys(ARMS),
        "artifacts": dict.fromkeys(ARTIFACTS),
        "dry_run": {m: dict.fromkeys(ARMS) for m in MODELS},
    }


def check_hashes(record, keys):
    exact(record, keys)
    require(
        all(valid_digest(x) for x in record.values()), "missing artifact fingerprint"
    )


def bind(plan, proof, anchor):
    """Trust the independent evaluator's pinned attestation, not a self-reported flag."""
    require(
        valid_digest(anchor) and digest(proof) == anchor,
        "missing or changed independent seal",
    )
    expected = skeleton(plan)
    exact(proof, expected)
    require(proof["plan"] == expected["plan"], "different protocol")
    check_hashes(proof["artifacts"], ARTIFACTS)
    check_hashes(proof["prompts"], ARMS)
    exact(proof["dry_run"], MODELS)
    for row in proof["dry_run"].values():
        check_hashes(row, ARMS)
    exact(proof["cases"], expected["cases"])
    for key, c in proof["cases"].items():
        orig = expected["cases"][key]
        exact(c, orig)
        require(
            c["mode"] == orig["mode"] and c["scope"] == orig["scope"], "changed scope"
        )
        require(
            c["isolation_verified"] is True
            and valid_digest(c["recheck"])
            and valid_digest(c["packet"]),
            "not rechecked",
        )
        if c["mode"] == "full":
            require(
                c["page_max"] is None and c["packet"] == orig["packet"],
                "full input drift",
            )
        else:
            require(
                c["packet"] != plan["cases"][key]["initial"], "full input cannot fit"
            )
            exact(c["page_max"], MODELS)
            require(
                all(
                    bounded(n, limits["reply_tokens"]) and n > 0
                    for n in c["page_max"].values()
                ),
                "page limit",
            )
        exact(c["first_tokens"], MODELS)
        for usage in c["first_tokens"].values():
            exact(usage, ARMS)
            require(
                all(
                    bounded(n, limits["context"] - 1) and n > 0 for n in usage.values()
                ),
                "first-turn reservation",
            )
    out = {}
    for slot in slots(plan):
        c = proof["cases"][slot["case"]]
        metadata = plan["cases"][slot["case"]]
        out[digest(slot)] = (
            slot
            | plan["models"][slot["model"]]
            | {
                "release": anchor,
                "scope": c["scope"],
                "packet": c["packet"],
                "mode": c["mode"],
                "snapshot": metadata["snapshot"],
                "prompt": proof["prompts"][slot["arm"]],
                "first_tokens": c["first_tokens"][slot["model"]][slot["arm"]],
            }
        )
    require(len(out) == 432, "wrong matrix")
    return out


def review_key(log):
    """Private join key for results. Never send this or the identity to a reviewer."""
    trace = [(e["kind"], e["request_sha256"], e["reply_sha256"]) for e in log["events"]]
    identity = log["identity"]
    return digest(
        [
            identity["scope"],
            identity["packet"],
            identity["release"],
            trace,
            log["submission"],
        ]
    )


def validate_calls(row):
    turns = row["turns"]
    require(
        type(turns) is list and len(turns) <= limits["model_calls"],
        "model request limit",
    )
    generated = prompt = duration = 0
    for i, t in enumerate(turns):
        exact(
            t,
            (
                "request",
                "reply",
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "generation_limit",
                "elapsed_ns",
            ),
        )
        require(valid_digest(t["request"]), "model request fingerprint")
        require(bounded(t["elapsed_ns"]), "model cost")
        duration += t["elapsed_ns"]
        p, n = t["prompt_tokens"], t["completion_tokens"]
        if t["reply"] is None:
            require(
                i == len(turns) - 1
                and row["stop"] == "service_failure"
                and p is None
                and n is None
                and t["total_tokens"] is None
                and bounded(
                    t["generation_limit"],
                    min(limits["per_turn"], limits["generated"] - generated),
                )
                and t["generation_limit"] > 0,
                "unknown usage only allowed on terminal service failure",
            )
            return {
                "model_calls": len(turns),
                "generated": None,
                "prompt_tokens": None,
                "model_ns": duration,
                "confirmed_generated": generated,
                "confirmed_prompt_tokens": prompt,
            }
        require(valid_digest(t["reply"]), "model reply fingerprint")
        require(
            bounded(p)
            and p > 0
            and bounded(n)
            and bounded(t["total_tokens"], limits["context"])
            and t["total_tokens"] == p + n,
            "model usage",
        )
        require(
            i or row["identity"]["first_tokens"] == p,
            "initial packet or accounting changed",
        )
        maximum = min(
            limits["context"] - p, limits["per_turn"], limits["generated"] - generated
        )
        require(
            bounded(t["generation_limit"], maximum)
            and 0 < t["generation_limit"]
            and n <= t["generation_limit"],
            "generation limit",
        )
        generated += n
        prompt += p
    return {
        "model_calls": len(turns),
        "generated": generated,
        "prompt_tokens": prompt,
        "model_ns": duration,
    }


def validate_log(auth, row):
    exact(
        row,
        (
            "identity",
            "turns",
            "events",
            "submission",
            "usage",
            "elapsed_ns",
            "meta_ns",
            "meta_calls",
            "stop",
        ),
    )
    ident = row["identity"]
    require(type(ident) is dict, "identity")
    key = digest({k: ident.get(k) for k in ("case", "model", "arm", "seed")})
    require(
        key in auth and digest(ident) == digest(auth[key]),
        "unknown slot or mismatched experiment",
    )
    tools = validate_events(row["events"])
    for e in row["events"]:
        if e["kind"] == "sql":
            expected = "compiler" if ident["arm"] in ("C", "D") else "model"
            require(e["actor"] == expected, "cross-arm SQL access")
        else:
            require(ident["mode"] == "index", "unexpected source paging")
    usage = tools | validate_calls(row)
    require(digest(usage) == digest(row["usage"]), "missing or incorrect usage")
    require(
        bounded(row["elapsed_ns"])
        and bounded(row["meta_ns"])
        and bounded(row["meta_calls"]),
        "metadata costs",
    )
    require(
        row["elapsed_ns"] >= max(usage["model_ns"], usage["tool_ns"], row["meta_ns"]),
        "elapsed time",
    )
    require(
        row["stop"]
        in (
            "submitted",
            "exhausted",
            "unsupported",
            "invalid",
            "service_failure",
            "execution_failure",
            "no_response",
        ),
        "stop reason",
    )
    if row["stop"] == "submitted":
        require(valid_digest(row["submission"]) and row["turns"], "no submission")
    else:
        require(row["submission"] is None, "submission after failure")
    return key


def reconcile(auth, logs):
    seen = set()
    stops = Counter()
    for row in logs:
        key = validate_log(auth, row)
        require(key not in seen, "duplicate repetition")
        seen.add(key)
        stops[row["stop"]] += 1
    return {
        "submissions": stops["submitted"],
        "failures": len(seen) - stops["submitted"],
        "stops": dict(stops),
        "missing": sorted(set(auth) - seen),
    }


def report(plan, proof=None, anchor=None, logs=None):
    ready = proof is not None
    if ready:
        auth = bind(plan, proof, anchor)
        results = reconcile(auth, [] if logs is None else logs)
        missing = len(results["missing"])
    else:
        require(
            anchor is None and logs is None,
            "release evidence required before log ingestion",
        )
        results = None
        missing = len(slots(plan))
    return {
        "ready": ready,
        "frozen": ready,
        "seal": anchor,
        "slots": len(slots(plan)),
        "slot_sha256": digest(slots(plan)),
        "plan_sha256": digest(plan),
        "models": plan["models"],
        "seeds": plan["seeds"],
        "limits": plan["limits"],
        "arms": plan["arms"],
        "intake_sha256": plan["intake"],
        "sources": dict(Counter(v["source"] for v in plan["cases"].values())),
        "intake_flags": dict(
            Counter(x for v in plan["cases"].values() for x in v["issues"])
        ),
        "accepted_logs": len(slots(plan)) - missing,
        "missing": missing,
        "accounting": results,
        "pending_attestations": []
        if ready
        else [
            "sealed_runtime_and_method_versions",
            "arm_prompts_and_development_traces",
            "evaluator_isolation_and_per_case_scope",
            "two_model_context_and_reply_limits",
            "blind_review_and_replay_protocol",
        ],
    }
