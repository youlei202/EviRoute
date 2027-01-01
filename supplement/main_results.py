"""Export the three manuscript tables and check the two paths in Figure 4(b)."""

import argparse
import csv
import re
from collections import defaultdict
from pathlib import Path

from admission import parse, pool_success, prefix_stats
from check import Counts, key, read
from queue_audit import GROUPS, check_figure_one, output_csv
from replay_budgets import BATCHES, WIDTHS, diagonal, front, sum_counts

ROOT = Path(__file__).resolve().parents[1]
RECORDS = ROOT / "studies/repair_e15/results"


def records(name):
    with (RECORDS / f"{name}.csv").open(newline="") as stream:
        return list(csv.DictReader(stream))


def screening_and_selection(totals):
    # The complete replay reconstructs both input files from the recorded actions.
    screen, gains = records("screen"), {}
    for r in records("selection"):
        gains[r["panel"], r["model"], r["rule"]] = r

    t1, t2 = [], []
    rules = ["M", "E", "uniform", "length", "distance", "forest", "all"]
    for row, group in zip(screen, GROUPS, strict=True):
        assert (row["panel"], row["model"]) == group
        x = totals[group + ("6x24",)]
        assert (int(row["N"]), int(row["e"])) == (x.N, x.e)
        t1.append(
            [
                *group,
                row["requests"],
                row["pair"],
                row["both"],
                x.N,
                x.e,
                f"{100 * x.e / x.N:.1f}",
            ]
        )
        selected = [gains[group + (rule,)] for rule in rules]
        assert [int(r["K"]) for r in selected] == [x.e] * 6 + [x.N]
        assert float(selected[1]["gain"]) == x.s
        t2.append([*group, *(f"{float(r['gain']):.2f}" for r in selected)])
    return {
        "tables/table1.csv": output_csv(
            ["panel", "model", "requests", "pair", "both", "N", "e", "empty_pct"], t1
        ),
        "tables/table2.csv": output_csv(
            [
                "panel",
                "model",
                "masked",
                "visible",
                "random",
                "length",
                "distance",
                "forest",
                "all",
            ],
            t2,
        ),
    }


def quota_table(totals):
    rows = []
    increases = [0, 0]
    for group in BATCHES:
        for width in WIDTHS:
            x = totals[group + (width,)]
            cutoff = x.L - x.b
            row = [
                *group,
                width,
                x.N,
                x.e,
                x.a,
                x.b,
                x.loss_other,
                x.p,
                x.ell,
                x.s,
                cutoff,
                x.L,
            ]
            quotas = []
            for c in (0, 1):
                f = front(x, c)
                fixed, equal = f[x.e], diagonal(f)
                assert 1 <= fixed <= x.N and 1 <= equal <= x.N
                increases[c] += equal > fixed
                g = max(c - cutoff, 0)
                row.extend(
                    [g, round(100 * g / x.b), fixed, equal, f"{equal / fixed:.2f}"]
                )
                quotas.append(f"{fixed} -> {equal}")
            if group == ("bird", "Gemma31B") and width == "1x4":
                print(
                    f"BIRD / Gemma, 1x4: {quotas[0]} calls to preserve the score, "
                    f"{quotas[1]} to gain one."
                )
            rows.append(row)
    assert increases == [6, 7]
    header = [
        "panel",
        "model",
        "width",
        "N",
        "e",
        "a",
        "b",
        "w",
        "p",
        "ell",
        "s",
        "C",
        "L",
    ]
    for c in (0, 1):
        header.extend(
            [
                f"g{c}",
                f"retained_pct_c{c}",
                f"fixed_c{c}",
                f"equal_c{c}",
                f"amplification_c{c}",
            ]
        )
    print(
        "Table 3: 64 quotas. Equal budgets increase the quota in 6/16 settings "
        "for preservation and 7/16 for one additional answer."
    )
    return output_csv(header, rows)


def pool_curves(x):
    """Compare every plotted ordinate to its exact sampling probability."""
    data = ROOT / "supplement/data/pool_ranks.csv"
    ranks = parse(data.read_text())["bird", "Gemma31B"]
    pools = prefix_stats(ranks, mask=7)
    tex = (ROOT / "figures/pool-points.tex").read_text()
    rows = []
    for path, start in [("Rebuilt", x.e), ("Frozen", 150)]:
        encoded = tex.split("\\def\\" + path + "PoolPath{%")[1].split("}")[0]
        plotted = re.findall(r"\(([\d.]+),([\d.]+)\)", encoded)
        for k, point in zip(range(start, 471), plotted, strict=True):
            pool = pools[k if path == "Rebuilt" else 150]
            pct = float(100 * pool_success(x, pool, k, 0))
            expected = (f"{0.41 * (k - x.e):.3f}", f"{6.8 * (pct - 89):.4f}")
            assert point == expected, (path, k, point, expected)
            rows.append([path, k, pool[0], f"{pct:.8f}"])
    print(f"Figure 4(b): {len(rows)} points checked against selector ranks.")
    return output_csv(["pool", "K", "pool_size", "preservation_pct"], rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, help="write the CSVs under a new directory"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run with assertions enabled.")
    groups = defaultdict(list)
    for r in read("counts"):
        groups[key(r)].append(Counts(*(int(r[q]) for q in Counts._fields)))
    totals = {k: sum_counts(v) for k, v in groups.items()}
    files = screening_and_selection(totals)
    files["tables/table3.csv"] = quota_table(totals)
    example = totals["bird", "Gemma31B", "1x4"]
    check_figure_one(example)
    files["figures/pool.csv"] = pool_curves(example)
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
    for name, text in files.items():
        if args.output:
            dest = args.output / name
            dest.parent.mkdir(exist_ok=True)
            dest.write_text(text, newline="\n")
        else:
            assert (ROOT / name).read_bytes() == text.encode(), name


if __name__ == "__main__":
    main()
