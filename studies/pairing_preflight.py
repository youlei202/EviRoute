"""Validate the pilot intake without dispatching any investigations.

The default check uses anonymous records only. --private is evaluator-side:
it reads staged packets and counts their tokens locally, never calls an LLM.
"""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "results" / "studies"
OUTPUT = DATA / "pairing" / "preflight.json"
GROUPS = ("pipeline", "copperline", "retail")
MODELS = ("Qwen3.6-27B", "gpt-oss-120b")
SEEDS = (11, 23, 47)
ARMS = ("A", "B", "C", "D")
CONTEXT = 65536
MAX_GENERATION = 8192
# Largest first-turn overhead for each service in the four-arm development run.
# Recheck against the recorded usage before applying it to a different packet.
OVERHEAD = dict(zip(MODELS, (631, 665), strict=True))
TOKENIZER_HASH = dict(
    zip(
        MODELS,
        (
            "5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42",
            "0614fe83cadab421296e664e1f48f4261fa8fef6e03e63bb75c20f38e37d07d3",
        ),
        strict=True,
    )
)
DIGESTS = {
    x + "_sha256" for x in ("visible", "snapshot", "judge", "sql", "initial", "rubric")
}
FLAGS = {"isolation", "read_verified", "source_verified"}
FIELDS = DIGESTS | FLAGS | {"id", "cost_scope", "transforms", "blockers", "tokens"}
CHANGES = {
    "fixed_clock",
    "materialized",
    "reconstructed",
    "generated",
    "reduced",
    "renamed",
    "dialect",
    "other",
}
ISSUES = {
    "source",
    "isolation",
    "scope",
    "catalog",
    "multi_sql",
    "dialect",
    "clock",
    "tool",
    "memory",
    "context",
    "rubric",
    "snapshot",
    "other",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def selected():
    spec = json.loads((DATA / "step4_manifest.json").read_text())
    roster = {}
    for g in GROUPS:
        source = next(s for s in spec["groups"] if s["group"] == g)
        screened = json.loads((DATA / f"step4_{g}_screening.json").read_text())
        rows = screened["rows"]
        require(
            [r["id"] for r in rows] == sorted(source["tree_sha_by_id"]),
            "screening order",
        )
        eligible = [
            r["id"]
            for r in rows
            if r.get("eligible") is True or r.get("state") == "qualified"
        ]
        ids = [
            r["id"]
            for r in rows
            if r.get("selected") is True or r.get("selection") == "selected"
        ]
        require(len(ids) == 6 and ids == eligible[:6], "screening cohort")
        roster[g] = ids
    return roster


def context_status(r):
    counts = r["tokens"]
    if counts is None:
        return "unknown"
    room = CONTEXT - max(counts[m] + OVERHEAD[m] for m in MODELS)
    if room <= 0:
        return "overflow"
    return "reduced_first_turn" if room < MAX_GENERATION else "room_for_full_turn"


def issues(r):
    require(set(r) == FIELDS, "unexpected fields")
    require(
        isinstance(r["id"], str) and re.fullmatch("[0-9a-f]{16}", r["id"]), "opaque ID"
    )
    for key in DIGESTS:
        v = r[key]
        require(
            v is None or (isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v)),
            "digest",
        )
    require(all(type(r[k]) is bool for k in FLAGS), "flags")
    require(r["cost_scope"] in ("snapshot_only", "unverified"), "cost scope")
    for field, allowed in (("transforms", CHANGES), ("blockers", ISSUES)):
        values = r[field]
        require(
            isinstance(values, list)
            and all(isinstance(x, str) and x in allowed for x in values)
            and values == sorted(set(values)),
            "unknown or duplicate codes",
        )
    flags = set(r["blockers"])
    if not r["source_verified"] or not r["visible_sha256"]:
        flags.add("source")
    if not r["initial_sha256"] or not r["sql_sha256"]:
        flags.add("scope")
    if not r["judge_sha256"] or not r["rubric_sha256"]:
        flags.add("rubric")
    if not r["isolation"]:
        flags.add("isolation")
    if not r["read_verified"]:
        flags.add("tool")
    if not r["snapshot_sha256"] or r["cost_scope"] == "unverified":
        flags.add("snapshot")
    counts = r["tokens"]
    if counts is not None:
        require(
            isinstance(counts, dict)
            and set(counts) == set(MODELS)
            and all(type(n) is int and n > 0 for n in counts.values()),
            "token counts",
        )
        require(r["initial_sha256"] is not None, "unbound token counts")
    if context_status(r) in {"unknown", "overflow"}:
        flags.add("context")
    return sorted(flags)


def review_scope(group, r):
    """Combine with the anonymous observation/report digest before joining labels."""
    if any(not r[k] for k in DIGESTS):
        return None
    keys = [group, r["id"]] + [r[k] for k in sorted(DIGESTS)]
    return hashlib.sha256(json.dumps(keys).encode()).hexdigest()


def report(groups, fit=None):
    roster = selected()
    require(set(groups) == set(roster), "missing or extra source")
    if fit is not None:
        require(set(fit) == set(roster), "semantic coverage missing source")
        for g, counts in fit.items():
            require(
                set(counts) == {"direct", "partial", "other", "uncertain"}
                and all(type(n) is int and n >= 0 for n in counts.values())
                and sum(counts.values()) == len(roster[g]),
                "semantic review must account for every case",
            )
    rows = []
    for g, ids in roster.items():
        require([r["id"] for r in groups[g]] == ids, "different selection or order")
        for r in groups[g]:
            gaps = issues(r)
            rows.append(
                {
                    "group": g,
                    **r,
                    "issues": gaps,
                    "review_scope": review_scope(g, r),
                    "context_estimate": context_status(r),
                }
            )
    return {
        "frozen": False,
        "completed_runs": 0,
        "cases": len(rows),
        "expected_runs": len(rows) * len(ARMS) * len(MODELS) * len(SEEDS),
        "arms": list(ARMS),
        "models": list(MODELS),
        "seeds": list(SEEDS),
        "screening_sha256": {
            g: sha(DATA / f"step4_{g}_screening.json") for g in GROUPS
        },
        "manifest_sha256": sha(DATA / "step4_manifest.json"),
        "tokenizer_sha256": TOKENIZER_HASH,
        "initial_overhead_estimate": OVERHEAD,
        "semantic_counts": fit,
        "cases_without_common_input_blocker": sum(
            not (set(r["issues"]) - {"multi_sql", "dialect"}) for r in rows
        ),
        "cases_without_known_input_blocker": sum(not r["issues"] for r in rows),
        "issue_counts": dict(
            sorted(Counter(i for r in rows for i in r["issues"]).items())
        ),
        "rows": rows,
    }


def sealed(path, expected):
    require(
        path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o077,
        "private file",
    )
    require(sha(path) == expected, "changed packet or rubric")


def packet(path, expected):
    sealed(path, expected)
    obj = json.loads(path.read_text())
    require(
        set(obj) == {"alert", "task", "catalog", "pipeline_sql", "contracts"},
        "unexpected public fields",
    )
    require(
        all(
            isinstance(obj[k], str) and obj[k].strip()
            for k in ("alert", "task", "pipeline_sql")
        ),
        "empty input",
    )
    require(
        isinstance(obj["contracts"], list)
        and all(isinstance(s, str) for s in obj["contracts"]),
        "contracts",
    )
    require(isinstance(obj["catalog"], dict) and obj["catalog"], "catalog")
    return obj


def counters(directory):
    import step4_mozilla
    from step4_model_inventory import MODELS as revisions
    from tokenizers import Tokenizer

    tokenizers = {}
    sample = json.dumps(step4_mozilla.initial(), sort_keys=True)
    for m in MODELS:
        repo = next(k for k in revisions if k.endswith("/" + m))
        path = (
            directory
            / "tokenizers"
            / ("models--" + repo.replace("/", "--"))
            / "snapshots"
            / revisions[repo][0]
            / "tokenizer.json"
        )
        require(sha(path) == TOKENIZER_HASH[m], "different tokenizer")
        t = Tokenizer.from_file(str(path))
        require(
            t.truncation is None and t.padding is None, "unexpected tokenizer limits"
        )
        tokenizers[m] = t
        n = len(t.encode(sample, add_special_tokens=False).ids)
        trials = [
            json.loads((DATA / "four" / "runs" / f"{m}-{arm}.json").read_text())
            for arm in ARMS
        ]
        require(
            max(r["turns"][0]["prompt_tokens"] - n for r in trials) == OVERHEAD[m],
            "development overhead changed",
        )
    return tokenizers


def evaluate(directory):
    models = counters(directory)
    groups = {}
    fit = {}
    for g, ids in selected().items():
        root = directory / g
        rows = json.loads((root / "public.json").read_text())
        require([r["id"] for r in rows] == ids, "unexpected private IDs")
        for r in rows:
            require("tokens" not in r, "counts supplied by external adapter")
            issues(r | {"tokens": None})
            filename = r["id"] + ".json"
            if r["rubric_sha256"]:
                sealed(root / "rubric" / filename, r["rubric_sha256"])
            r["tokens"] = None
            if r["isolation"] and r["initial_sha256"]:
                obj = packet(root / "initial" / filename, r["initial_sha256"])
                payload = json.dumps(obj, sort_keys=True)
                require(r["id"] not in payload, "evaluator id inside task")
                r["tokens"] = {
                    m: len(t.encode(payload, add_special_tokens=False).ids)
                    for m, t in models.items()
                }
        groups[g] = rows
        fit[g] = json.loads((root / "fit_counts.json").read_text())
    return report(groups, fit)


def verify(data):
    groups = {g: [] for g in GROUPS}
    require(data["semantic_counts"] is not None, "pending review of semantic scope")
    for row in data["rows"]:
        require(
            set(row)
            == FIELDS | {"issues", "group", "review_scope", "context_estimate"},
            "unexpected public data",
        )
        groups[row["group"]].append({k: row[k] for k in FIELDS})
    require(
        report(groups, data["semantic_counts"]) == data, "summary or bindings changed"
    )


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument(
        "--private", type=Path, help="rebuild evaluator-side checks in memory"
    )
    args.add_argument(
        "--export", action="store_true", help="write anonymous records under results"
    )
    cli = args.parse_args()
    if cli.export:
        require(cli.private, "need a private root for export")
        data = evaluate(cli.private)
        verify(data)
        OUTPUT.parent.mkdir(exist_ok=True)
        OUTPUT.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    else:
        data = json.loads(OUTPUT.read_text())
        verify(data)
        if cli.private:
            require(data == evaluate(cli.private), "private recheck differs")
    print(
        json.dumps(
            {
                k: data[k]
                for k in (
                    "cases",
                    "expected_runs",
                    "completed_runs",
                    "cases_without_known_input_blocker",
                    "issue_counts",
                    "frozen",
                )
            }
        )
    )
