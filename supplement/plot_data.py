"""Rebuild the Spider frontier and frozen-score plots from integer counts."""

import csv
from math import comb
from pathlib import Path

from check import distribution
from frontier import frontier

BASE = Path(__file__).resolve().parent
FIG = BASE.parent / "figures"


def counts(width):
    with (BASE / "data" / "counts.csv").open() as f:
        rows = [
            r
            for r in csv.DictReader(f)
            if (r["panel"], r["model"], r["cap"]) == ("spider", "32B", width)
        ]
    return {
        col: sum(int(r[col]) for r in rows)
        for col in ("N", "p", "z", "ell", "a", "b", "loss_other", "stop_hits")
    }


def path(pts):
    return " --\n".join(f"({x:.3f},{y:.3f})" for x, y in pts)


def store(name, points):
    return "\\def\\" + name + "{" + path(points) + "}\n"


def chance(k, B, x):
    m = B - x["a"]
    e = x["p"] + x["z"] + x["ell"]
    drop = m - min(m, k - e)
    limit = x["p"] - x["ell"] - x["a"] - 17
    b = x["b"]
    assert b <= m <= x["N"] - e - x["loss_other"]
    return sum(
        comb(b, j) * comb(m - b, drop - j) for j in range(min(limit, drop) + 1)
    ) / comb(m, drop)


def stairs(xy):
    prev = None
    for i, (x, y) in enumerate(xy):
        if prev is None or y != prev:
            if prev is not None:
                yield (x, prev)
            yield (x, y)
        prev = y
    yield x, y


def main():
    x = counts("2x8")
    stop = x.pop("stop_hits")
    f = frontier(**x, c=17)
    assert f[121] == 205 and f[560] == 560 and stop == 1030
    data = "% Produced by supplement/plot_data.py from data/counts.csv.\n"
    data += store(
        "GapCurve",
        stairs([(201 * (B - 36) / 644, (f[B] - B + 25) * 0.8) for B in range(36, 681)]),
    )
    for name in ("FixedCurve", "EqualCurve"):
        pts = [
            (
                201 * (k - 125) / 515,
                100 * chance(k, 121 if name == "FixedCurve" else k, x),
            )
            for k in range(125, 641)
        ]
        data += store(name, pts)
    (FIG / "frontier-points.tex").write_text(data)
    scores = "% The frozen Spider/Qwen queue has only neutral outside effects.\n"
    for name, cap in zip(("Wide", "Middle", "Narrow"), ("6x24", "4x12", "2x8")):
        y = counts(cap)

        def floor(k, y=y):
            return stop + distribution(y["p"], y["z"], y["ell"], min(125, k))[0]

        if cap == "6x24":
            assert floor(121) == 1083
        if cap == "2x8":
            assert (floor(109), floor(110), floor(125)) == (1064, 1065, 1073)
        scores += store(
            "Score" + name,
            stairs(
                [(190 * (k - 75) / 79, 2.4 * (floor(k) - 1048)) for k in range(75, 155)]
            ),
        )
    (FIG / "quality-points.tex").write_text(scores)
    # BIRD with Gemma at 1x4, c=0 (Section 4 3-panel frontier figure)
    with (BASE / "data" / "counts.csv").open() as f:
        grows = [
            r
            for r in csv.DictReader(f)
            if (r["panel"], r["model"], r["cap"]) == ("bird", "Gemma31B", "1x4")
        ]
    g = {
        col: sum(int(r[col]) for r in grows)
        for col in ("N", "p", "z", "ell", "a", "b", "loss_other", "stop_hits")
    }
    gstop = g.pop("stop_hits")
    gf = frontier(**g, c=0)
    assert gstop == 904 and gf[70] == 121 and gf[470] == 470

    def gchance(k, B):
        m = B - g["a"]
        e = g["p"] + g["z"] + g["ell"]
        drop = m - min(m, k - e)
        limit = g["p"] - g["ell"] - g["a"]
        b = g["b"]
        assert b <= m <= g["N"] - e - g["loss_other"]
        return sum(
            comb(b, j) * comb(m - b, drop - j)
            for j in range(min(limit, drop) + 1)
        ) / comb(m, drop)

    gdata = "% Produced by supplement/plot_data.py from data/counts.csv.\n"
    gdata += store(
        "GemmaFrontierCurve",
        stairs([(126 * B / 560, 92 * gf[B] / 560) for B in range(0, 561)]),
    )
    for name in ("GemmaFixedCurve", "GemmaEqualCurve"):
        pts = [
            (
                126 * (k - 70) / 450,
                0.92 * 100 * gchance(k, 70 if name == "GemmaFixedCurve" else k),
            )
            for k in range(70, 521)
        ]
        gdata += store(name, pts)
    alpha_pts = []
    for i in range(101):
        last_fail = 0
        for k in range(1, g["N"] + 1):
            bk = ((100 - i) * 70 + i * k) // 100
            if gf[bk] > k:
                last_fail = k
        alpha_pts.append((126 * i / 100, 92 * (last_fail + 1 - 100) / 400))
    gdata += store("GemmaAlphaCurve", alpha_pts)
    (FIG / "gemma-frontier-points.tex").write_text(gdata)

    # 55 leave-one-database-out quotas on BIRD with Gemma at 1x4, c=0
    f70s, eqs = [], []
    cols = ("N", "p", "z", "ell", "a", "b", "loss_other")
    for r in grows:
        sub = {c: g[c] - int(r[c]) for c in cols}
        fs = frontier(**sub, c=0)
        f70s.append(fs[70])
        last_fail = 0
        for k in range(1, sub["N"] + 1):
            if fs[k] > k:
                last_fail = k
        eqs.append(last_fail + 1)
    assert len(f70s) == 55 and min(f70s) == 116 and max(f70s) == 122
    assert min(eqs) == 347 and max(eqs) == 876
    rdata = "% Produced by supplement/plot_data.py from data/counts.csv.\n"

    def jitter_list(vals, base_y, spread=7.5):
        # Deterministic vertical offsets grouped by value to avoid exact overlap
        buckets = {}
        out = []
        for v in sorted(vals):
            buckets.setdefault(v, []).append(v)
        for v, items in sorted(buckets.items()):
            n = len(items)
            for idx in range(n):
                dy = 0.0 if n == 1 else spread * (2 * idx / (n - 1) - 1)
                x = 205 * v / 900
                out.append(f"{x:.2f}/{base_y + dy:.2f}")
        return ",".join(out)

    rdata += "\\def\\RobustFixedDots{" + jitter_list(f70s, 72.0, 9.0) + "}\n"
    rdata += "\\def\\RobustEqualDots{" + jitter_list(eqs, 28.0, 9.0) + "}\n"
    (FIG / "robustness-points.tex").write_text(rdata)

    # 32-run discovery heatmap & retention-fraction scaling collapse (Section 6.3)
    with (BASE / "data" / "counts.csv").open() as f:
        all_rows = list(csv.DictReader(f))
    batches = [
        ("bird", "32B", "BQ", 3),
        ("bird", "Gemma31B", "BG", 2),
        ("spider", "32B", "SQ", 1),
        ("spider", "Gemma31B", "SG", 0),
    ]
    widths = ["6x24", "4x12", "2x8", "1x4"]
    w_tiles = []
    scatter = {tag: [] for _, _, tag, _ in batches}
    cov_count = 0
    for panel, model, tag, ridx in batches:
        for cidx, w in enumerate(widths):
            sub = [
                r
                for r in all_rows
                if (r["panel"], r["model"], r["cap"]) == (panel, model, w)
            ]
            x = {c: sum(int(r[c]) for r in sub) for c in cols}
            e = x["p"] + x["z"] + x["ell"]
            s = x["p"] - x["ell"]
            pair = []
            for c in (0, 1):
                fv = frontier(**x, c=c)
                fx = fv[e]
                lf = 0
                for k in range(1, x["N"] + 1):
                    if fv[k] > k:
                        lf = k
                eq = lf + 1
                amp = eq / fx
                g = x["a"] + x["b"] + c - s
                if g <= 0:
                    cov_count += 1
                gp_pct = 100.0 * max(0, g) / x["b"]
                sx = 170.0 * gp_pct / 88.0
                sy = 96.0 * (amp - 0.8) / 4.6
                scatter[tag].append(f"{sx:.2f}/{sy:.2f}")
                pair.append((fx, eq, amp))
            w_tiles.append((ridx, cidx, pair[0], pair[1]))
    assert cov_count == 18

    def fill_name(amp):
        if amp >= 3.0:
            return "ampHi"
        if amp >= 1.5:
            return "ampMd"
        if amp > 1.0 + 1e-9:
            return "ampLo"
        return "white"

    def tile_text(fx, eq, amp):
        if eq > fx:
            return f"\\textbf{{{amp:.2f}$\\times$}} {{\\fontsize{{5.8}}{{6.5}}\\selectfont {fx}$\\to${eq}}}"
        return f"{{\\color{{black!55}}1.00$\\times$}} {{\\fontsize{{5.8}}{{6.5}}\\selectfont\\color{{black!55}}{fx}}}"

    wdata = "% Produced by supplement/plot_data.py from data/counts.csv.\n"
    wdata += "\\def\\WorkloadTiles{%\n"
    for ridx, cidx, p0, p1 in w_tiles:
        x0 = cidx * 58
        y0 = ridx * 24
        f0, t0 = fill_name(p0[2]), tile_text(*p0)
        f1, t1 = fill_name(p1[2]), tile_text(*p1)
        wdata += f"  \\fill[{f0}] ({x0},{y0+12}) rectangle ({x0+58},{y0+24});\n"
        wdata += f"  \\fill[{f1}] ({x0},{y0}) rectangle ({x0+58},{y0+12});\n"
        wdata += f"  \\draw[black!18,line width=.25pt] ({x0},{y0+12})--({x0+58},{y0+12});\n"
        wdata += f"  \\draw[black!35,line width=.4pt] ({x0},{y0}) rectangle ({x0+58},{y0+24});\n"
        wdata += f"  \\node[font=\\fontsize{{6.4}}{{7}}\\selectfont] at ({x0+29},{y0+18}) {{{t0}}};\n"
        wdata += f"  \\node[font=\\fontsize{{6.4}}{{7}}\\selectfont] at ({x0+29},{y0+6}) {{{t1}}};\n"
    wdata += "}\n"
    for tag, pts in scatter.items():
        wdata += f"\\def\\Scatter{tag}{{{','.join(pts)}}}\n"
    (FIG / "workload-points.tex").write_text(wdata)


if __name__ == "__main__":
    main()
