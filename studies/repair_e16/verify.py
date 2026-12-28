"""Verify the post hoc quota analysis using Python 3.12 and its standard library."""

import argparse
import csv
import hashlib
from math import comb
from pathlib import Path
import tempfile

from frontier import HERE, FULL, build, ev, save, tr


def check_inputs():
    for manifest in (HERE / "release.sha256", ev.HERE / "release.sha256"):
        for line in manifest.read_text().splitlines():
            sha, relative = line.split("  ")
            with (HERE.parents[1] / relative).open("rb") as src:
                assert hashlib.file_digest(src, "sha256").hexdigest() == sha, relative
    tr.check_inputs()


def prior(name):
    with (ev.HERE / "results" / f"{name}.csv").open() as f:
        return list(csv.DictReader(f))


def check_prior(tables):
    """Reconcile the shared E15 quantities at their published precision."""
    caps = {(r["panel"], r["model"], r["cap"]): r for r in tables["caps"]}
    assert len(caps) == len(tables["caps"]) == 18
    for row in prior("caps"):
        r = caps[row["panel"], row["model"], row["cap"]]
        assert all(r[name] == int(row[name]) for name in ("N", "s", "L", "U"))
        assert r["G"] == int(row["gap"])
    for row in prior("risk"):
        r = caps[row["panel"], row["model"], FULL]
        for name in ("N", "e", "s", "a", "b", "Kstar", "K95", "joint"):
            assert r[name] == int(row[name])
        assert r["L_at_Kstar"] == row["L_at_star"]
        for field, column in (
            ("R_at_Kstar_pct", "risk_at_star"),
            ("R_before_pct", "risk_previous"),
            ("R_at_pct", "risk_at_95"),
        ):
            assert abs(r[field] / 100 - float(row[column])) < 5.01e-8
    transfers = {(r["model"], r["target"]): r for r in tables["transfer"]}
    for row in prior("transfer"):
        target = {"safe": "K95", "expected": "Kstar"}[row["target"]]
        r = transfers[row["model"], target]
        for name in ("original_K", "original_N", "K", "N", "L_K", "U_K"):
            assert str(r[name]) == row[name]
        assert abs(r["R_at_pct"] / 100 - float(row["loss_probability"])) < 5.01e-8


def check_example(rows):
    # Spider Qwen 2x8. In this range the worst outside prefix has K-21 calls
    # and no losses. Dropping at least 6 of its 15 wins erases a 6-answer gap.
    assert len(rows) == 1407
    for k in range(125, 1292):
        r = rows[k]
        assert (r["K"], r["U_K"], r["R_at_pct"]) == (k, 16, 0)
        assert abs(r["L_K"] - (22 - 104 * 15 / (k - 21))) < 5.01e-10
        missed = sum(comb(15, j) * comb(k - 36, 104 - j) for j in range(6, 16))
        assert r["strict_at_pct"] == round(100 * missed / comb(k - 21, 104), 8)


def main():
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Copy verified CSVs to a new directory")
    args = parser.parse_args()
    check_inputs()
    tables = build()
    check_prior(tables)
    check_example(tables["example"])
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work)
        save(tables, directory)
        results = HERE / "results"
        assert {f.name for f in directory.glob("*.csv")} == {f.name for f in results.glob("*.csv")}
        for f in directory.glob("*.csv"):
            assert f.read_bytes() == (results / f.name).read_bytes(), f.name
        if args.output:
            args.output.mkdir(parents=True, exist_ok=False)
            for f in directory.glob("*.csv"):
                (args.output / f.name).write_bytes(f.read_bytes())
    print(
        "Verified 18 field budgets, exact risks, quota transfer, incumbent queues and database contrasts."
    )


if __name__ == "__main__":
    main()
