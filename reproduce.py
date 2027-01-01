"""Reproduce the budget amplification results offline using Python 3.12."""

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def run(script, *args, cwd=ROOT, verbose=False):
    """Use a fresh interpreter to keep the archived studies' import paths separate."""
    print(f"  {script} {' '.join(map(str, args))}".rstrip(), flush=True)
    proc = subprocess.run(
        [sys.executable, "-BS", script, *args],
        cwd=cwd,
        check=False,
        stdout=None if verbose else subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    if proc.returncode:
        if proc.stdout:
            print(proc.stdout, file=sys.stderr)
        raise SystemExit(f"{script} failed (exit {proc.returncode})")


def check_generated(verbose):
    # These three generators normally write into their own source tree.
    with tempfile.TemporaryDirectory() as work:
        dest = Path(work)
        shutil.copytree(
            ROOT / "supplement",
            dest / "supplement",
            ignore=shutil.ignore_patterns(
                "scenarios.csv", "spider-frontier.csv", "shares.tex", "__pycache__"
            ),
        )
        (dest / "figures").mkdir()
        for name in ("audit_frontier", "shares", "plot_data"):
            run(f"supplement/{name}.py", cwd=dest, verbose=verbose)
        generated = [
            "supplement/data/scenarios.csv",
            "supplement/data/spider-frontier.csv",
            "supplement/data/shares.tex",
        ]
        generated.extend(
            f"figures/{name}-points.tex"
            for name in (
                "gemma-frontier",
                "robustness",
                "frontier",
                "quality",
                "workload",
            )
        )
        for path in generated:
            if (dest / path).read_bytes() != (ROOT / path).read_bytes():
                raise SystemExit(f"Regenerated file differs: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--full",
        action="store_true",
        help="also replay the recorded histories and exhaustively test small cases",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="show individual audit logs"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Use Python without -O so the scientific checks are enabled.")

    print("Checking the main tables, queue policies and figures.")
    run("supplement/main_results.py", verbose=True)
    source = ["--source", "."] if args.full else []
    for script in ("queue_audit", "selector_paths", "admission", "retention"):
        extra = ["--exhaustive"] if script == "retention" and args.full else []
        run(f"supplement/{script}.py", *source, *extra, verbose=args.verbose)
    if args.full:
        print("Replaying the frozen experiments and checking the supplement.")
        run("paper/reproduce.py", verbose=args.verbose)
        run("paper/test_evidence.py", verbose=args.verbose)
        run("supplement/verify.py", ".", verbose=args.verbose)
        run("supplement/replay_budgets.py", ".", verbose=args.verbose)
        for script in ("arity", "check", "enumerate_checks"):
            run(f"supplement/{script}.py", verbose=args.verbose)
        check_generated(args.verbose)
        print(
            "Full replay passed, including database deletions and exhaustive frontier checks."
        )
    print("All requested checks passed.")


if __name__ == "__main__":
    main()
