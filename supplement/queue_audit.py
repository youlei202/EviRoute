"""Replay a change to the review rule using only aggregate, scored outcomes.

With no arguments, check the archived tables. With --source PATH, also
rebuild the anonymized prefix counts from EviRoute revision 1ebe129.
Use --export DIR to write a separate copy of the derived files.
"""

import argparse
import csv
import io
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

from audit_frontier import quantile
from check import Counts, distribution, key, read, success, threshold
from frontier import query
from replay_budgets import BATCHES, WIDTHS, diagonal, front, sum_counts

BASE = Path(__file__).parent / "data"
GROUPS = BATCHES + [("reserved", model) for model in ("32B", "Gemma31B")]
FIELDS = ("panel", "model", "rank", "inside", "wins", "ties", "losses")
LABELS = ["BIRD Q", "BIRD G", "Spider Q", "Spider G", "Res. Q", "Res. G"]


def archive(root):
    sys.path.insert(0, str(root.resolve()))
    from studies.repair_e16 import frontier as fr

    pred = {tuple(r[:4]): r[4] for r in fr.ev.records(fr.HERE / "data/masked.jsonl.gz")}
    for p, model in GROUPS:
        rows = fr.histories(p, model, pred)
        order = sorted(
            (r for r in rows if r["score"] > 0), key=lambda r: (-r["score"], r["idx"])
        )
        inside, other = 0, Counter()
        for rank, row in enumerate(order, 1):
            if row["E"]:
                inside += row["d"]
            else:
                other[row["d"]] += 1
            yield p, model, rank, inside, other[1], other[0], other[-1]
    assert not pred


def output_csv(fields, rows):
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(fields)
    writer.writerows(rows)
    return stream.getvalue()


def histories(text):
    prefixes = defaultdict(lambda: [(0, 0, 0, 0)])
    for row in csv.DictReader(io.StringIO(text)):
        seq = prefixes[row["panel"], row["model"]]
        assert int(row["rank"]) == len(seq)
        vals = tuple(int(row[x]) for x in FIELDS[3:])
        diffs = tuple(v - u for u, v in zip(seq[-1], vals))
        assert min(diffs[1:]) >= 0 and sum(map(abs, diffs)) <= 1
        seq.append(vals)
    return prefixes


def value(k, x, plan):
    """The lower score quantile over allocation, given one realized plan."""
    _, wins, ties, losses = plan
    if k <= x.e:
        return x.stop_hits + quantile(x.p, x.z, x.ell, k)
    return (
        x.stop_hits
        + x.s
        + quantile(wins, ties, losses, min(k - x.e, wins + ties + losses))
    )


def old(x, plan):
    inside, wins, _, losses = plan
    return x.stop_hits + inside + wins - losses


def endpoints(x, c, base, prefix):
    F = front(x, c)
    fixed = prefix[base]
    limit = sum(fixed[1:])
    cap = min(base, x.a + limit)
    levels = range(1, x.N + 1)
    bounded = [min(k, x.a + sum(prefix[k][1:])) for k in levels]
    assert bounded == sorted(bounded)
    growing = query(F, lambda k: bounded[k - 1])
    held = query(F, lambda k: min(k, x.a + limit))
    known = [value(k, x, fixed) - old(x, fixed) for k in levels]
    moving = [value(k, x, prefix[k]) - old(x, prefix[k]) for k in levels]

    # Independent check for our two restricted families. Every permitted
    # worst prefix here contains no losses, so the longest one dominates.
    for constant, expected in [(True, F[cap]), (False, growing)]:
        gains = []
        for k in levels:
            B = base if constant else k
            L = sum(prefix[B][1:])
            if k <= x.e:
                gains.append(quantile(x.p, x.z, x.ell, k) - min(B, x.a + min(L, x.b)))
            else:
                m = min(B - x.a, L)
                assert 0 <= m <= x.N - x.e - x.loss_other
                u = min(x.b, m)
                gains.append(x.s - x.a - u + quantile(u, m - u, 0, min(k - x.e, m)))
        assert (threshold(gains, c) or x.N + 1) == expected
    return [
        limit,
        F[base],
        diagonal(F),
        F[cap],
        held,
        growing,
        threshold(known, c),
        threshold(moving, c),
    ]


def check_figure_one(x):
    """Verify both panels for BIRD Gemma 1x4 from the recorded counts."""
    assert (x.stop_hits, x.e, x.s, x.a, x.b) == (904, 70, 16, 11, 22)
    incumbent = x.stop_hits + x.a + x.b
    needed = incumbent - (x.stop_hits + x.s)
    assert (incumbent, needed) == (937, 17)
    k = 121
    for cap, expected_pct in [(70, "97.46"), (121, "0.12")]:
        m = cap - x.a
        assert x.b <= m <= x.N - x.e - x.loss_other
        _, counts, total = distribution(x.b, m - x.b, 0, min(k - x.e, m))
        probability = Fraction(sum(n for v, n in counts.items() if v >= needed), total)
        assert round(100 * probability, 2) == Fraction(expected_pct)
    F = front(x, 0)
    assert (F[x.e], diagonal(F)) == (121, 470)


def run(prefixes):
    data = defaultdict(list)
    for r in read("counts"):
        data[key(r)].append(Counts(*(int(r[field]) for field in Counts._fields)))
    totals = {k: sum_counts(rows) for k, rows in data.items()}
    cases, scores, tex = [], [], []
    for label, (panel, model) in zip(LABELS, GROUPS):
        group = panel, model
        w = totals[group + (WIDTHS[0],)]
        seq = prefixes[group]
        seq = seq + [seq[-1]] * (w.N + 1 - len(seq))
        assert len(seq) == w.N + 1
        for c in (0, 1, 17):
            if c == 17 and panel == "reserved":
                continue
            base = w.e if c < 17 else diagonal(front(w))
            for idx, width in enumerate(WIDTHS[:1] if panel == "reserved" else WIDTHS):
                x = totals[group + (width,)]
                assert (w.N, w.e, w.a, w.b) == (x.N, x.e, x.a, x.b)
                vals = endpoints(x, c, base, seq)
                results = ["inf" if v is None or v > x.N else v for v in vals]
                cases.append([panel, model, width, c, base, *results])
                if c == 1:
                    items = [
                        label if not idx else "",
                        "$" + width.replace("x", r"{\times}") + "$",
                        base,
                        *results,
                    ]
                    tex.append(
                        " & ".join(map(str, items)).replace("inf", r"$\infty$") + r"\\"
                    )
                if c != 17:
                    continue
                y = [value(k, x, seq[base]) for k in range(1, x.N + 1)]
                if idx == 0:
                    H, best = y[base - 1], max(y[:base])
                first = next((k for k, t in enumerate(y, 1) if t >= H), "inf")
                scores.append(
                    [
                        panel,
                        model,
                        width,
                        H,
                        first,
                        threshold(y, H) or "inf",
                        max(y),
                        best,
                    ]
                )
            if c == 1 and label not in ("Res. Q", "Res. G"):
                tex.append(r"\midrule")
        quantile.cache_clear()
    check_figure_one(totals["bird", "Gemma31B", "1x4"])
    bird = totals["bird", "32B", "2x8"]
    assert (bird.stop_hits, bird.e, bird.s, bird.a, bird.b) == (722, 97, 24, 5, 26)
    assert prefixes["bird", "32B"][97] == (1, 1, 84, 1)
    assert [
        round(100 * float(success(bird, k, c)), 4)
        for k, c in [(156, 0), (157, 0), (167, 1), (168, 1)]
    ] == [94.9641, 95.3997, 94.8573, 95.2409]
    narrow = [r for r in scores if r[2] != WIDTHS[0]]
    assert len(narrow) == 12
    assert [sum(r[i] != "inf" for r in narrow) for i in [4, 5]] == [4, 3]
    assert sum(r[6] >= r[7] for r in narrow) == 3
    targets = [r for r in cases if r[3] == 17]
    assert len(targets) == 16 and all(r[8] == r[9] for r in targets)
    assert sum(r[11] != "inf" for r in targets if r[2] != WIDTHS[0]) == 8
    print("Validated Figure 1, the Qwen example, 52 relative comparisons and 16 score curves.")
    return {
        "scopes.csv": output_csv(
            [
                "panel",
                "model",
                "width",
                "c",
                "base",
                "nonempty_limit",
                "all_fixed",
                "all_equal",
                "bounded_fixed",
                "bounded_static_equal",
                "bounded_growing_equal",
                "known_fixed",
                "known_equal",
            ],
            cases,
        ),
        "idling.csv": output_csv(
            [
                "panel",
                "model",
                "width",
                "H",
                "first",
                "persistent",
                "peak",
                "wide_peak_at_B0",
            ],
            scores,
        ),
        "scopes.tex": "\n".join(tex) + "\n",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    name = "prefix_counts.csv"
    raw = (
        output_csv(FIELDS, archive(args.source))
        if args.source
        else (BASE / name).read_text()
    )
    files = {name: raw, **run(histories(raw))}
    for filename, text in files.items():
        if args.export:
            args.export.mkdir(exist_ok=True, parents=True)
            (args.export / filename).write_text(text)
        else:
            assert text == (BASE / filename).read_text(), filename
            print("Checked", filename)


if __name__ == "__main__":
    main()
