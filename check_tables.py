"""Check the published cells using the bundled rows or a separate LaTeX checkout."""

import argparse
import csv
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
results = ROOT / "paper/results"
theory = ROOT / "theory/results"


def read(name, folder=results):
    with (folder / (name + ".csv")).open() as fp:
        return list(csv.DictReader(fp))


def fix(v):
    """Normalize TeX spacing and thousands separators without dropping interval boundaries."""
    text = re.sub(r"(\\textbf|\\;|\\%|\\,|[{}$\s])", "", str(v))
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)


def table(doc, label):
    t = (
        doc.split("\\label{tab:" + label + "}", 1)[1]
        .split(r"\midrule", 1)[1]
        .split(r"\bottomrule", 1)[0]
        .replace(r"\midrule", "")
    )
    return [[fix(k) for k in r.split("&")] for r in t.split("\\\\") if r.strip()]


def cols(r, keys):
    return [r[k] for k in keys.split()]


def check(doc):
    count = 0

    def match(name, i, vals, start=2):
        nonlocal count
        row = table(doc, name)[i]
        if start == 2:
            expected = ["BIRD", "", "Spider", "", "Reserved", ""][i], ["Qwen", "Gemma"][i % 2]
            assert tuple(row[:2]) == expected, (name, i, row[:2])
        if start == 1:
            assert row[0] == ["BIRD", "Spider", "Total"][i], (name, i, row[0])
        got = row[start:]
        want = [fix(v) for v in vals]
        assert got == want, (name, i, got, want)
        count += len(vals)

    for i, row in enumerate(read("table1_rentals")):
        match("rentals", i, cols(row, "id q_fields c_fields shared Q B C"), 0)

    audit = read("audit", theory)
    for i, r in enumerate(audit):
        match("audit", i, list(r.values())[1:], 1)
    match("audit", 2, [sum(int(r[k]) for r in audit) for k in list(audit[0])[1:]], 1)

    for i, (panel, model) in enumerate(
        [(d, m) for d in ["bird", "spider"] for m in ["32B", "Gemma31B"]]
    ):

        def one(name, folder=results, *, panel=panel, model=model, **kw):
            items = [
                r
                for r in read(name, folder)
                if r["panel"] == panel
                and r["model"] == model
                and all(r[k] == v for k, v in kw.items())
            ]
            assert len(items) == 1, (name, panel, model)
            return items[0]

        def cost(a):
            return one("policy_costs", ROOT, policy=a)

        g = one("agreement", theory)
        s = one("sensitivity", theory)
        c = cost("T(I)")
        match("screen", i, cols(one("table2_eligibility"), "n pair both empty nonempty"))
        match(
            "margins",
            i,
            cols(g, "n empty z_empty q_empty")
            + [
                g["won"] + "/" + g["lost"],
                g["L"],
                g["changed"],
                c["D_10"] + "/" + c["D_01"],
                g["U"],
                "{:.2f}".format(float(s["gap_pp"])),
                "[{:.2f},{:.2f}]".format(float(s["p00625"]), float(s["p99375"])),
                "{:.2f}".format(float(s["unique_ref_weight_pp"])),
            ],
        )
        r = one("table3_agreement")
        match(
            "continuations",
            i,
            cols(r, "n I M Q B C")
            + [g["F"]]
            + [
                r[a + "_gains"] + "/" + r[a + "_losses"]
                for a in ("M_vs_I", "Q_vs_M", "B_vs_Q", "C_vs_B", "C_vs_I")
            ]
            + cols(r, "D"),
        )
        r = one("table4_shared_errors")
        match(
            "shared",
            i,
            cols(r, "wrong shared before after")
            + [r["gains"] + "/" + r["losses"], "{:+.2f}".format(float(r["pp"]))],
        )
    revision = ROOT / "studies/repair_e15/results"
    analysis = ROOT / "studies/repair_e16/results"
    endpoints = [
        r for r in read("contrast", analysis) if r["wide"] == "6x24" and r["narrow"] == "1x4"
    ]
    fixed = read("incumbent", analysis)
    frontier = read("caps", analysis)
    assert (len(endpoints), len(fixed), len(frontier)) == (4, 18, 18)
    selections = read("selection", revision)
    sweep = read("caps", revision)
    groups = read("risk", revision)
    assert len(groups) == 6 and len(sweep) == 16 and len(selections) == 66
    for i, r in enumerate(groups):

        def same_group(d):
            return (d["panel"], d["model"]) == (r["panel"], r["model"])

        (wide,) = [d for d in frontier if same_group(d) and d["cap"] == "6x24"]
        old = {d["old"]: d for d in fixed if same_group(d)}
        keys = "e s a b Kstar K95"
        assert cols(wide, keys) == cols(r, keys)
        match(
            "quota",
            i,
            cols(r, "e s a b Kstar")
            + [f"{100 * float(r['risk_at_star']):.2f}"]
            + cols(wide, "K95 strict_over_U_95")
            + cols(old["stop"], "K95 strict_over_U_95")
            + cols(old["masked_pos"], "K95 strict_over_U_95"),
        )

        gain = {d["rule"]: float(d["gain"]) for d in selections if same_group(d)}
        assert len(gain) == 11
        vals = [f"{gain['uniform']:.2f}"]
        for rule in ("length", "distance", "forest", "E", "M", "F", "C", "joint", "all"):
            v = gain[rule]
            vals.append(str(int(v)) if v.is_integer() else f"{v:.2f}")
        match("selection", i, cols(r, "N e") + vals)
        if i < 4:
            caps = [d for d in sweep if same_group(d)]
            assert [d["cap"] for d in caps] == ["1x4", "2x8", "4x12", "6x24"]
            (endpoint,) = [d for d in endpoints if same_group(d)]
            delta, lower, upper = [float(v) for v in cols(endpoint, "delta_pp lo9875 hi9875")]
            match(
                "caps",
                i,
                [v for d in caps for v in cols(d, "D L U gap")]
                + [f"{delta:.2f} [{lower:.2f},{upper:.2f}]"],
            )
    for name, n in {
        "screen": 4,
        "margins": 4,
        "quota": 6,
        "selection": 6,
        "audit": 3,
        "shared": 4,
        "continuations": 4,
        "rentals": 2,
        "caps": 4,
    }.items():
        assert len(table(doc, name)) == n, name
    assert count == 388, count
    print("Checked", count, "data cells including all quota thresholds and reference counts.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "manuscript", nargs="?", type=Path, help="directory containing main.tex and sections/"
    )
    args = parser.parse_args()
    if args.manuscript is None:
        doc = (ROOT / "paper/table_rows.tex").read_text()
    else:
        sections = sorted(args.manuscript.glob("sections/*.tex"))
        if not sections:
            parser.error("Expected a manuscript directory containing sections/*.tex")
        doc = "\n".join(p.read_text() for p in sections)
    check(doc)
