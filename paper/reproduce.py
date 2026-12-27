#!/usr/bin/env python3
"""Regenerate the paper's tables and check the values drawn by its three TikZ plots."""
import argparse
import hashlib
from pathlib import Path
import re
import tempfile

from evidence import HERE, GROUPS, score
from tables import build


def verify_figures(files):
    """Match the plotted coordinates, signs and counts to the recomputed pairs."""
    figures = HERE / "figures"
    bars = re.findall(r"\{([IMQBC])-([IMQBC])\}/(\d+)/(\d+)/\{([+-]?\d+)\}",
                      (figures / "paired.tex").read_text())
    assert len(bars) == 5
    for (a, b, losses, gains, net), row in zip(bars, files["figure1_paired"], strict=True):
        assert (a, b, int(losses), int(gains), int(net)) == tuple(
            row[k] for k in ("arm", "base", "losses", "gains", "net")), row
    marks = re.compile(r"/(-?\d*\.\d+)/(-?\d*\.\d+)/(-?\d*\.\d+)/"
                       r"\{([+-]?\d+\.\d+)\}/\{(\d+)/(\d+)\}")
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
    print("Verified 7 tables, 25 plotted comparisons and supplementary CSVs.")
    print("Full workload with safeguards. C minus Q, adjusted 98.75% intervals")
    for r in files["table5_samplers"]:
        print(f"{r['panel']:6} {r['model']:9} {r['pp']:+5.2f} pp "
              f"[{r['lower']:+5.2f}, {r['upper']:+5.2f}]   "
              f"field substitution bound {r['bound_pp']:.2f} pp")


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
