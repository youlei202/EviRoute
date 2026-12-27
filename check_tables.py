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


def interval(r):
    return (
        "{:+.2f}[{:.2f},{:.2f}]".format(*tuple(float(r[k]) for k in ("pp", "lower", "upper")))
    ).replace("-0.00", "0.00")


def cols(r, keys):
    return [r[k] for k in keys.split()]


def check(doc):
    count = 0

    def match(name, i, vals, start=2):
        nonlocal count
        row = table(doc, name)[i]
        if start == 2:
            expected = ["BIRD", "", "Spider", ""][i], ["Qwen", "Gemma"][i % 2]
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
        q = one("quotas", theory)
        match(
            "quota",
            i,
            cols(q, "e s g_empty g_other at_empty threshold")
            + ["{:.2f}".format(float(q["threshold_pct"]))],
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
        r = one("table5_samplers")
        f = one("guarded", theory)
        match(
            "bound",
            i,
            cols(r, "n Q B C")
            + [f["F"], interval(r), r["changed"], f["U"], r["D"]]
            + [
                "{:.2f}".format(float(r["bound_pp"])),
                r["set_gain"] + "/" + r["set_loss"],
                r["order_gain"] + "/" + r["order_loss"],
            ],
        )
        match(
            "selective", i, [interval(one("table6_displays", base=a)) for a in ("safe_C", "joint")]
        )
        policies = ["I", "T(I)", "M", "Q", "F", "C"]
        match(
            "cost",
            i,
            [cost(k)["hits"] for k in ("T(I)", "C")]
            + [cost(k)["mean_sql"] for k in policies[1:]]
            + [cost(k)["mean_tokens"] for k in policies],
        )
    assert count == 312, count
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
