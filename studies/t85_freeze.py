"""Build or verify the method manifest. This never creates a T6 evaluation receipt."""

import argparse
import json
import sys
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path

from pairing_preflight import ARMS, MODELS, SEEDS, TOKENIZER_HASH
from step4_model_inventory import MODELS as REVISIONS
from step4_tool_smoke import PROFILES
from t6_freeze_access import limits, require
from t73_catalog import ROOT
from t82 import PLANS
from t85 import VERSION

OUTPUT = ROOT / "results/studies/t85"
LOCK = OUTPUT / "method.json"
OLD = ROOT / "results/studies/t83/supplement/sources.sha256"


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def manifest():
    sources = {}
    for line in OLD.read_text().splitlines():
        expected, name = line.split()
        require(
            Path(name).parent == Path("studies") and name.endswith(".py"),
            "unexpected source",
        )
        require(sha(ROOT / name) == expected, "legacy source drift: " + name)
        sources[name] = expected
    for name in (
        "t83_supplement_audit.py",
        "t85.py",
        "t85_client.py",
        "t85_layers.py",
        "t85_check.py",
        "test_t85.py",
        "t85_freeze.py",
        "t85_design.md",
        "t85.md",
    ):
        sources["studies/" + name] = sha(ROOT / "studies" / name)
    sources[str(OLD.relative_to(ROOT))] = sha(OLD)
    sources["results/studies/t85/checks.json"] = sha(OUTPUT / "checks.json")
    models = {}
    for m in MODELS:
        (repo,) = [r for r in REVISIONS if r.endswith("/" + m)]
        models[repo] = {
            "revision": REVISIONS[repo][0],
            "tokenizer_sha256": TOKENIZER_HASH[m],
            "profile": PROFILES[m.lower()],
        }
    return {
        "method": VERSION,
        "files": sources,
        "python": list(sys.version_info[:2]),
        "packages": {
            k: version(k) for k in ["duckdb", "sqlglot", "tokenizers", "pyyaml"]
        },
        "models": models,
        "arms": ARMS,
        "seeds": SEEDS,
        "limits": limits,
        "fixed_plans": PLANS,
        "layers": ["investigate", "fixed_pair", "fixed_requests"],
        "scope": "method_only",
        "official_evaluation_authorized": False,
    }


def canonical():
    return (
        json.dumps(
            manifest(), ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
        )
        + "\n"
    ).encode()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--create", action="store_true")
    args = parser.parse_args()
    wire = canonical()
    if args.create:
        with LOCK.open("xb") as f:
            f.write(wire)
    require(wire == LOCK.read_bytes(), "method lock mismatch")
    print(VERSION, sha(LOCK))


if __name__ == "__main__":
    main()
