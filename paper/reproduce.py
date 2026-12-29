#!/usr/bin/env python3
"""Reproduce the SQL review policies, nine tables and six figures offline."""

import argparse
import csv
import hashlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import budget_figures
from evidence import GROUPS, HERE, score
from tables import build


def verify_policy_figure(costs):
    """Figure 2 uses two overlapping subsets of the BIRD Qwen agreements."""
    data = next(
        r for r in costs if (r["panel"], r["model"], r["policy"]) == ("bird", "32B", "T(I)")
    )
    tex = (HERE / "figures/policy.tex").read_text()
    panels = re.findall(r"\((\d+)\)\}/\{[^}]+\}/(\d+)/(\d+)/(\d+)/(\d+)", tex)
    for prefix, cells in zip("ED", panels, strict=True):
        counts = [int(data[f"{prefix}_{ij}"]) for ij in ("00", "01", "10", "11")]
        assert list(map(int, cells)) == [sum(counts), *counts], prefix
    win, loss = int(data["E_01"]), int(data["E_10"])
    assert f"$L={win}-{loss}={win - loss}$" in tex
    assert f"$U={data['D_10']}$" in tex


def verify_policies(folder):
    root = HERE.parent

    def run(script, *args, **kwargs):
        return subprocess.run(
            [sys.executable, "-BS", script, *args], cwd=root, check=True, **kwargs
        )

    run("theory/check.py", "--out", folder.resolve() / "theory")
    run("verify_scan.py")
    verify_files(folder / "theory", root / "theory/results")
    costs = run("summarize_policies.py", stdout=subprocess.PIPE).stdout.decode("utf-8")
    assert costs.splitlines() == (root / "policy_costs.csv").read_text().splitlines()
    (folder / "policy_costs.csv").write_text(costs, newline="\n")
    verify_policy_figure(csv.DictReader(costs.splitlines()))
    run("theory/test_risk.py")
    run("studies/repair_e15/verify.py", "--output", folder.resolve() / "revision")
    run("studies/repair_e16/verify.py", "--output", folder.resolve() / "two_budgets")
    run("studies/repair_e17/verify.py", "--output", folder.resolve() / "common_targets")
    budget_figures.check(folder / "two_budgets", folder / "common_targets")
    run("check_tables.py")


def verify_figures(files):
    """Match the plotted coordinates, signs and counts in Figures 4 through 6."""
    figures = HERE / "figures"
    bars = re.findall(
        r"\{([IMQBC])-([IMQBC])\}/(\d+)/(\d+)/\{([+-]?\d+)\}", (figures / "paired.tex").read_text()
    )
    assert len(bars) == 5
    for (a, b, losses, gains, net), row in zip(bars, files["figure1_paired"], strict=True):
        assert (a, b, int(losses), int(gains), int(net)) == tuple(
            row[k] for k in ("arm", "base", "losses", "gains", "net")
        ), row
    marks = re.compile(
        r"/(-?\d*\.\d+)/(-?\d*\.\d+)/(-?\d*\.\d+)/"
        r"\{([+-]?\d+\.\d+)\}/\{(\d+)/(\d+)\}"
    )
    for name, table, arms in (
        ("nonempty", "figure2_nonempty", (("C", "M"), ("C", "I"))),
        ("workloads", "figure3_workloads", (("Q", "M"), ("C", "M"), ("safe_C", "safe_Q"))),
    ):
        coords = marks.findall((figures / (name + ".tex")).read_text())
        rows = {(r["panel"], r["model"], r["arm"], r["base"]): r for r in files[table]}
        order = [(p, m, a, b) for a, b in arms for p, m in GROUPS]
        assert len(rows) == len(files[table]) == len(order)
        for key, (low, point, high, label, gains, losses) in zip(order, coords, strict=True):
            r = rows[key]
            for value, field in zip((low, point, high), ("lower", "pp", "upper"), strict=True):
                assert abs(float(value) - r[field]) <= 0.0000501, (key, field)
            assert label == f"{r['pp']:+.2f}", key
            assert (int(gains), int(losses)) == (r["gains"], r["losses"]), key


def verify_inputs():
    root = HERE.parent
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        expected, path = line.split("  ", 1)
        with (root / path).open("rb") as fp:
            if hashlib.file_digest(fp, "sha256").hexdigest() != expected:
                raise ValueError(f"Input checksum mismatch for {path}")


def verify_files(folder, expected):
    actual_names = {p.name for p in folder.glob("*.csv")}
    listed = {p.name for p in expected.glob("*.csv")}
    if actual_names != listed:
        raise ValueError(f"Different file sets: {sorted(actual_names ^ listed)}")
    for name in sorted(actual_names):
        if (folder / name).read_bytes() != (expected / name).read_bytes():
            raise ValueError(f"Recomputed output differs from {expected / name}")


def reproduce(folder):
    files = build()
    verify_figures(files)
    for name, rows in files.items():
        score.save(folder / (name + ".csv"), rows)
    verify_files(folder, HERE / "results")
    verify_policies(folder)
    print("Verified 9 tables and 6 figures, including 25 paired comparisons in Figures 4–6.")
    print("Sharp bounds in correct answers. Quotas count reviews on a fixed batch.")
    with (folder / "two_budgets/caps.csv").open() as fp:
        for r in csv.DictReader(fp):
            print(
                f"{r['panel']:8} {r['model']:9} {r['cap']:5}  N={r['N']:>4}   "
                f"L={r['L']:>2}   U={r['U']:>2}   K*={r['Kstar'] or '-':>3}   "
                f"K95={r['K95']:>3}   K+95={r['strict_over_U_95'] or '-':>3}"
            )
    with (folder / "common_targets/targets.csv").open() as f:
        print("Spider Qwen, fixed gain over all schedules or fixed absolute score over stopping")
        for row in csv.DictReader(f):
            if (row["panel"], row["model"], row["c"]) == ("spider", "32B", "17"):
                print(
                    f"{row['cap']:5}  gain 17: {row['K95_all'] or '-':>3}   "
                    f"{row['absolute_target']} hits: {row['K95_stop']:>3}"
                )
    with (folder / "theory/audit.csv").open() as f:
        groups = list(csv.DictReader(f))
    lookups = sum(int(r["required_groups"]) for r in groups)
    total = sum(int(r["groups"]) for r in groups)
    print(f"Reference lookups for the four discovery margins: {lookups:,} of {total:,}")
    print("Full workload with safeguards. C minus Q, adjusted 98.75% intervals")
    for r in files["table5_samplers"]:
        print(
            f"{r['panel']:6} {r['model']:9} {r['pp']:+5.2f} pp "
            f"[{r['lower']:+5.2f}, {r['upper']:+5.2f}]   "
            f"field substitution bound {r['bound_pp']:.2f} pp"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="keep the regenerated CSVs in a new directory")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O so the study checks are active.")
    verify_inputs()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
        reproduce(args.output)
    else:
        with tempfile.TemporaryDirectory() as work:
            reproduce(Path(work))


if __name__ == "__main__":
    main()
