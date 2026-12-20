"""Replay synthetic T8.3 model actions offline. Never send an inference request.

Verify the paid input and SQL observations before reviewing conclusions. Live
records contain text actions, usage and response digests, not raw server bodies.
A replay checks consistency, not provider authenticity or independent grading.
"""

import argparse
import json
from hashlib import sha256
from itertools import product
from pathlib import Path

import t81_check
import t82_fixture
import t83_sites
from pairing_preflight import ARMS
from step4_tool_smoke import PROFILES
from t6_freeze import validate_calls
from t6_freeze_access import limits, require, validate_events
from t81_fixtures import cases
from t83_client import ClientError, Live, _digest
from t83_dev import FILES, checkpoints, counters, trial, verify_trace

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "results/studies/t83/live"
CACHE = Path.home() / ".cache/eviroute/t83/tokenizers"
TASKS = {
    "views": {"case": cases()[4]},
    "proposal": {"batch": (1024, "x", "far", "ready")},
    "full": {"batch": (1024, "x", "far", "ready"), "full": True},
}
PROFILES_83 = ("q36", "oss")


def check_source():
    for line in (LIVE / "sources.sha256").read_text().splitlines():
        digest, name = line.split()
        require(
            Path(name).parent == Path("studies") and name.endswith(".py"), "source path"
        )
        require(
            sha256((ROOT / name).read_bytes()).hexdigest() == digest,
            "code drift: " + name,
        )


class Recorded:
    def __init__(self, row, options=None):
        self.options = options
        self.data = row
        self.model = Live(row["profile"]).model
        self.turns = []
        self.diagnostics = []
        self.responses = iter(
            m["content"] for m in row["messages"] if m["role"] == "assistant"
        )

    def complete(self, messages, remaining, seed):
        n = len(self.diagnostics)
        info = self.data["diagnostics"][n]
        self.diagnostics.append(info)
        if n < len(self.data["turns"]):
            t = self.data["turns"][n]
            self.turns.append(t)
            limit = min(
                remaining,
                limits["per_turn"],
                limits["context"] - info["tokenized_prompt"],
            )
            require(
                t["generation_limit"] == limit
                and info["elapsed_ns"] == t["elapsed_ns"],
                "wrong generation limit or time",
            )
            payload = {
                "model": self.model,
                "messages": messages,
                **PROFILES[self.model.lower()],
                "seed": seed,
                "max_tokens": limit,
            }
            if self.options is not None:
                payload.update(self.options(messages))
            require(t["request"] == _digest(payload), "model input mismatch")
            if t["reply"] is not None:
                require(
                    all(
                        info[k] == t[k]
                        for k in ("completion_tokens", "prompt_tokens", "total_tokens")
                    ),
                    "wrong usage",
                )
                require(
                    info["prompt_delta"]
                    == t["prompt_tokens"] - info["tokenized_prompt"],
                    "wrong prompt estimate",
                )
        if info["error"]:
            raise ClientError(info["error"])
        return next(self.responses)


def replay(row, profile, name, arm, counts, *, repeat=None):
    require(
        (row["profile"], row["arm"], row["seed"], row["kind"])
        == (profile, arm, 11, "development"),
        "wrong slot",
    )
    require(row["tools"] == validate_events(row["events"]), "tool accounting")
    require(row["usage"] == validate_calls(row), "model accounting")
    require(
        row["elapsed_ns"]
        >= row["tools"]["tool_ns"] + row["usage"]["model_ns"] + row["meta_ns"],
        "time accounting",
    )
    verify_trace(row)
    require(row["checkpoints"] == checkpoints(row), "checkpoint drift")
    with trial(arm, counts, **TASKS[name]) as t:
        rerun = t.run(Recorded(row), 11) if repeat is None else repeat(t, row)
    for k in (
        "turns",
        "diagnostics",
        "messages",
        "trace",
        "submit",
        "stop",
        "observations",
        "identity",
        "source_mode",
        "meta_calls",
    ):
        require(rerun[k] == row[k], "replay changed " + k)
    for old, new in zip(row["events"], rerun["events"], strict=True):
        require({**old, "cost_ns": new["cost_ns"]} == new, "tool receipt changed")
    return {
        "stop": row["stop"],
        "source": row["tools"]["source"],
        "sql": row["tools"]["sql"],
        "failed_reads": row["tools"]["failed"],
        "truncated": row["tools"]["truncated"],
        "calls": row["usage"]["model_calls"],
        "generated": row["usage"]["generated"],
        "nonzero_prompt_deltas": sum(
            d.get("prompt_delta", 0) != 0 for d in row["diagnostics"]
        ),
        "sql_plans": [
            r["tag"]
            for r, e in zip(row["trace"], row["events"], strict=True)
            if e["kind"] == "sql"
        ],
    }


def reference():
    """Independent literal SQL edits and per-key checks, never in prompts."""
    case = TASKS["views"]["case"]
    results = []
    with t81_check.connect() as db:
        db.execute(case["setup"])
        expected = t81_check.counts(db, "SELECT * FROM " + case["roster"])
        for views, sql in t81_check.independent_variants(case["views"], case["sql"]):
            path, text = next(
                (k, v)
                for k, v in {**views, "report": sql}.items()
                if {**case["views"], "report": case["sql"]}[k] != v
            )
            actual = t81_check.counts(db, t81_check.inline(views, sql))
            results.append(
                {
                    "file": path + ".sql",
                    "edit": text,
                    "missing": (expected - actual).total(),
                    "extra": (actual - expected).total(),
                }
            )
    with t81_check.connect() as db:
        batch = TASKS["proposal"]["batch"]
        t82_fixture.install(db, *batch)
        t82_fixture.verify(db, *batch)
        counts = t81_check.counts(db, FILES["alt_x.sql"])
        require(counts == t82_fixture.oracle(*batch[:3])["x"], "reference discrepancy")
        violations = [(k, n) for k, n in counts.items() if n != 1]
    return {"views": results, "alt_x_violations": violations}


def check_post(counts):
    results = {}
    for profile, arm, branch in product(PROFILES_83, "CD", ("plain", "located")):
        raw = (LIVE / profile / f"views-{arm}.json").read_bytes()
        path = LIVE / f"post-{profile}-{arm}-{branch}.json"
        body = path.read_bytes()
        data = json.loads(body)
        call = Recorded(
            {
                "profile": profile,
                **data,
                "messages": [{"role": "assistant", "content": data.get("raw", "")}],
            }
        )
        rebuilt = t83_sites.run(json.loads(raw), counts, branch, call)
        require(
            {**rebuilt, "branch": branch, "source": sha256(raw).hexdigest()} == data,
            "readout drift " + str(path),
        )
        results[path.stem] = {
            "stop": data["stop"],
            "prefix": data.get("prefix_sha256"),
            "sha256": sha256(body).hexdigest(),
            "prompt": sum(t["prompt_tokens"] for t in call.turns),
            "generated": sum(t["completion_tokens"] for t in call.turns),
        }
    return results


def audit(counts, partial=False):
    check_source()
    slots = {
        f"{m}/{name}-{arm}": (m, name, arm)
        for m, name, arm in product(PROFILES_83, TASKS, ARMS)
    }
    files = {str(p.relative_to(LIVE).with_suffix("")): p for p in LIVE.glob("*/*.json")}
    require(files.keys() <= slots.keys(), "unknown position")
    require(partial or slots.keys() == files.keys(), "incomplete roster")
    checked = {}
    for slot, (model, task, arm) in slots.items():
        if slot in files:
            raw = files[slot].read_bytes()
            try:
                checked[slot] = {
                    **replay(json.loads(raw), model, task, arm, counts),
                    "sha256": sha256(raw).hexdigest(),
                }
            except Exception as exc:
                raise ValueError(f"{slot}: {exc}") from exc
    return {
        "kind": "development replay only",
        "expected": len(slots),
        "missing": sorted(slots.keys() - files.keys()),
        "trials": checked,
        "reference": reference(),
        "post": check_post(counts) if not partial else None,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--partial", action="store_true")
    p.add_argument("--tokenizers", type=Path, default=CACHE)
    args = p.parse_args()
    print(
        json.dumps(
            audit(counters(args.tokenizers), args.partial), ensure_ascii=False, indent=2
        )
    )
