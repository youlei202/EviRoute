"""Recompute the supplementary tables and figure using an EviRoute checkout.

Run python3.12 -BS supplement/verify.py . from the repository root.
No GPU, model, database files or third-party imports are needed by default.
"""

import argparse
import ast
import csv
import hashlib
import runpy
import sqlite3
import sys
import textwrap
from io import StringIO
from math import log2
from pathlib import Path

BASE = Path(__file__).resolve().parent
SOURCE = "1ebe129fb84e5cf913f752bfcabf06ea8b963886"
GROUPS = [("bird", "32B"), ("bird", "Gemma31B"), ("spider", "32B"), ("spider", "Gemma31B")]
CAPS = ["1x4", "2x8", "4x12", "6x24"]
LABELS = ["BIRD, Qwen", "BIRD, Gemma", "Spider, Qwen", "Spider, Gemma"]
QUESTION = "Which login names have user type Senior Citizen?"
SCHEMA = "visits : user_id , login , age_code , site_id , user_type"


def csv_rows(file):
    with file.open(newline="") as stream:
        return list(csv.DictReader(stream))


def csv_string(rows):
    out = StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def table(rows):
    return "".join(" & ".join(map(str, row)) + r"\\" + "\n" for row in rows)


def literal(file, name):
    assign = next(
        n
        for n in ast.parse(file.read_text()).body
        if isinstance(n, ast.Assign)
        and any(isinstance(v, ast.Name) and v.id == name for v in n.targets)
    )
    return ast.literal_eval(assign.value)


def display(s):
    # The PDF wraps the logical lines. The .txt files preserve exact bytes.
    lines = []
    for line in s.splitlines():
        lines.extend(textwrap.wrap(line, width=56, break_on_hyphens=False) or [""])
    return "\\begin{Verbatim}[fontsize=\\small]\n" + "\n".join(lines) + "\n\\end{Verbatim}\n"


def prompts(root, files, planner):
    st = root / "studies"
    module = runpy.run_path(str(st / "repair_e11c/prompt.py"))
    header = literal(st / "repair_e11b/prepare_bird.py", "HEADER")
    pair = literal(st / "repair_e13/qwen_mask.py", "PAIR")
    user = (
        "SQLite tables and columns\n@SCHEMA@\n"
        + pair
        + "current executable query, @ROWS@ rows and @COLS@ columns returned\n@SQL1@\n"
        "current executable query, @ROWS@ rows and @COLS@ columns returned\n@SQL2@\n\n"
        "Additional database observations\n@REPORT@\n\nRequest and business context\n"
        "@REQUEST@\n\nFinal answer: KEEP or one read-only SQLite query."
    )
    draft = header + "@RAWSCHEMA@\nRequest:\n@REQUEST@"
    for name, txt in (("draft", draft), ("system", module["SYSTEM"]), ("review", user)):
        files["messages/" + name + ".txt"] = txt
        files["messages/" + name + ".tex"] = display(txt)
    trace = (BASE / "trace.sql").read_text()
    ddl, rest = trace.split("-- Draft 1\n")
    d1, rest = rest.split("-- Draft 2\n")
    d2, repair = rest.split("-- The hand-written repair\n")
    drafts = [d1.strip(), d2.strip()]
    cx = sqlite3.connect(":memory:")
    cx.executescript(ddl)
    for sql in drafts:
        cursor = cx.execute(sql)
        assert len(cursor.description) == 1 and cursor.fetchall() == []
    assert cx.execute(repair).fetchall() == [("Ada",), ("Cal",)]
    item = {"schema": SCHEMA, "question": QUESTION}
    paid = {
        "prefix": [{"sql": q, "failure": None, "rows": 0, "cols": 1} for q in drafts],
        "raw": drafts,
    }
    fields = 'visits("user_id", "login", "age_code", "site_id", "user_type")'

    def render(report):
        return module["render"](item, paid, report).replace("\nEarlier attempt\n", pair, 1)

    args = {
        "SCHEMA": fields,
        "REQUEST": QUESTION,
        "SQL1": drafts[0],
        "SQL2": drafts[1],
        "ROWS": "0",
        "COLS": "1",
        "REPORT": "Unavailable.",
    }
    expanded = user
    for name, value in args.items():
        expanded = expanded.replace("@" + name + "@", value)
    assert expanded == render("")
    files["messages/example-M.txt"] = expanded
    files["messages/example-draft.txt"] = draft.replace("@RAWSCHEMA@", SCHEMA).replace(
        "@REQUEST@", QUESTION
    )
    if planner:
        pl = runpy.run_path(str(root / "paper/reorder_example.py"))["load_planner"]()
        pl.inv.TABLES, pl.inv.WIDTH = 1, 4
        expected = {
            "Q": ["user_type", "user_id", "login", "age_code"],
            "C": ["login", "age_code", "site_id", "user_id"],
            "B": ["user_id", "login", "age_code", "site_id"],
        }
        for arm, ctx in [("Q", {"prefix": [], "raw": []}), ("C", paid)]:
            probe, plan = pl.sample_only(item, ctx)
            rows = cx.execute(probe).fetchall()
            assert plan == [("visits", expected[arm])]
            files["messages/probe-" + arm + ".sql"] = probe + ";\n"
            files["messages/example-" + arm + ".txt"] = pl.render(
                item, paid, "pair", pl.report(plan, rows, item)
            )
        new, reordered = pl.reorder(
            plan, rows, pl.question_order(pl.inv.schema_of(SCHEMA), QUESTION)
        )
        assert new == [("visits", expected["B"])]
        files["messages/example-B.txt"] = render(pl.report(new, reordered, item))
    cx.close()


def plot(records):
    points = {(r["panel"], r["model"], r["cap"], int(r["c"])): r for r in records}
    assert len(records) == len(points) == 912
    out = []
    for j, key in enumerate(GROUPS):
        for col, field in enumerate(["K95_all", "K95_stop"]):
            x0, y0 = 30 + 254 * col, -119 * j
            out.append(r"\begin{scope}[shift={(" + f"{x0},{y0}" + ")}]")
            out.append(r"\axes{" + str(col) + "}{" + LABELS[j] + "}")
            for idx, cap in enumerate(CAPS):
                pts = []
                valid = True
                for c in range(57):
                    r = points[*key, cap, c]
                    if not r[field]:
                        valid = False
                        continue
                    assert valid
                    k = int(r[field])
                    xx = 204 * c / (56 if col else 36)
                    yy = 84 * k / 130 if col else 84 * log2(k / 16) / log2(1536 / 16)
                    assert 0 <= xx <= 204 and 0 <= yy <= 84
                    pts.append(f"({xx:.3f},{yy:.3f})")
                sty = "abcd"[idx]
                out.append(r"\draw[curve" + sty + "] plot coordinates {")
                out.extend(" ".join(pts[i : i + 5]) for i in range(0, len(pts), 5))
                out.append("};")
                out.append(r"\endmark{" + sty + "}{" + pts[-1] + "}")
            out.append(r"\end{scope}")
    return "\n".join(out) + "\n"


def sensitivity(root, files, targets):
    from studies.repair_e16 import frontier as fr
    from theory.risk import Risk

    pred = {tuple(r[:4]): r[4] for r in fr.ev.records(fr.HERE / "data/masked.jsonl.gz")}
    intervals = {
        (r["panel"], r["model"], r["cap"]): r for r in csv_rows(fr.ev.HERE / "results/caps.csv")
    }
    original = {
        (r["panel"], r["model"], r["cap"]): r for r in csv_rows(fr.HERE / "results/sensitivity.csv")
    }
    fixed = {(r["panel"], r["model"], r["cap"]): r for r in targets if r["c"] == "17"}
    counts = []
    for panel, model in GROUPS + [("reserved", "32B"), ("reserved", "Gemma31B")]:
        rows = fr.histories(panel, model, pred.copy())
        for cap in CAPS[-1:] if panel == "reserved" else CAPS:
            for db in sorted({r["db"] for r in rows}):
                subset = [r for r in rows if r["db"] == db]
                x, (pos, ties, losses), upper = fr.at_cap(subset, cap)
                counts.append(
                    {
                        "panel": panel,
                        "model": model,
                        "cap": cap,
                        "db": db,
                        "N": x.n,
                        "p": pos,
                        "z": ties,
                        "ell": losses,
                        "a": x.g_empty,
                        "b": x.g_other,
                        "loss_other": x.loss_other,
                        "U": upper,
                        "stop_hits": sum(r["I"] for r in subset),
                    }
                )
    assert len(counts) == 784
    files["data/counts.csv"] = csv_string(counts)
    records, tex = [], []
    for j, (panel, model) in enumerate(GROUPS):
        rows = fr.histories(panel, model, pred)
        dbs = sorted({r["db"] for r in rows})
        for i, cap in enumerate(CAPS):
            key = (panel, model, cap)
            orig = original[key]
            ref = intervals[key]
            by_db = []
            for db in dbs:
                x, v, u = fr.at_cap([r for r in rows if r["db"] != db], cap)
                k = Risk(x, v[-1], target=17).threshold()
                lower = x.s - x.g_empty
                assert (k is not None) == (lower >= 17)
                by_db.append(
                    {
                        "panel": panel,
                        "model": model,
                        "cap": cap,
                        "omit": db,
                        "N": x.n,
                        "e": x.e,
                        "s": x.s,
                        "negative": v[-1],
                        "a": x.g_empty,
                        "b": x.g_other,
                        "loss_other": x.loss_other,
                        "L": lower,
                        "U": u,
                        "G": lower - u,
                        "K95_c17": k,
                    }
                )
            records.extend(by_db)

            def span(field, observations=by_db):
                vals = [r[field] for r in observations if r[field] is not None]
                return (min(vals), max(vals)) if vals else None

            def span_text(field):
                pair = span(field)
                return f"$[{pair[0]},{pair[1]}]$" if pair else r"$\varnothing$"

            assert span("G") == tuple(int(orig[k]) for k in ["min_G", "max_G"])
            feasible = sum(r["K95_c17"] is not None for r in by_db)
            first = (r"\midrule " if j else "") + LABELS[j] if not i else ""
            tex.append(
                [
                    first,
                    "$" + cap.replace("x", r"{\times}") + "$",
                    ref["L"],
                    span_text("L"),
                    fixed[key]["K95_all"] or r"$\varnothing$",
                    f"{feasible}/{len(dbs)}",
                    span_text("K95_c17"),
                    "$" + ref["gap"] + "$",
                    span_text("G"),
                    f"$[{float(ref['lo95']):.2f},{float(ref['hi95']):.2f}]$",
                ]
            )
    assert len(records) == 756
    files["data/omissions.csv"] = csv_string(records)
    files["data/omissions.tex"] = table(tex)


def costs(root, files):
    charges = csv_rows(root / "policy_costs.csv")
    probes = csv_rows(root / "studies/repair_e15/results/probe.csv")
    costs = []
    for j, key in enumerate(GROUPS):
        for i, (pol, rule) in enumerate([("T(I)", "E"), ("Q", "all")]):
            (a,) = [r for r in charges if (r["panel"], r["model"], r["policy"]) == (*key, pol)]
            (b,) = [r for r in probes if (r["panel"], r["model"], r["rule"]) == (*key, rule)]
            costs.append(
                [
                    LABELS[j] if not i else "",
                    "All" if i else "Empty",
                    int(a["reviews"]),
                    int(a["hits"]),
                    int(a["sql"]),
                    int(a["tokens"]),
                    int(float(b["rows"])),
                    float(b["ms"]),
                ]
            )
    names = ("reviews", "hits", "sql", "tokens", "rows", "probe_ms")
    files["data/costs.csv"] = csv_string(
        [
            dict(
                panel=GROUPS[j // 2][0],
                model=GROUPS[j // 2][1],
                scope=r[1],
                **dict(zip(names, r[2:], strict=True)),
            )
            for j, r in enumerate(costs)
        ]
    )
    totals = [[sum(r[i] for r in costs[j::2]) for i in range(2, 8)] for j in [0, 1]]
    assert [v[2] for v in totals] == [10102, 15391]
    assert [v[4] for v in totals] == [166850, 2109140]
    costs.extend([[r"\midrule Pooled", "Empty", *totals[0]], ["", "All", *totals[1]]])
    files["data/costs.tex"] = table(
        [r[:2] + [f"{v:,}" for v in r[2:-1]] + [f"{r[-1]:,.2f}"] for r in costs]
    )


def main():
    if not __debug__:
        raise SystemExit("Run without -O.")
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("repo", type=Path)
    options.add_argument(
        "--planner", action="store_true", help="also replay SQLGlot selection and probes"
    )
    options.add_argument("--output", type=Path, help="export generated files to a new directory")
    args = options.parse_args()
    root = args.repo.resolve()
    sys.path.insert(0, str(root))
    files = {}
    for n in [15, 16, 17]:
        for line in (root / f"studies/repair_e{n}/release.sha256").read_text().splitlines():
            sha, name = line.split("  ")
            assert hashlib.sha256((root / name).read_bytes()).hexdigest() == sha, name
    targets = csv_rows(root / "studies/repair_e17/results/targets.csv")
    files["data/targets.csv"] = csv_string(targets)
    files["data/curves.tex"] = plot(targets)
    prompts(root, files, args.planner)
    sensitivity(root, files, targets)
    costs(root, files)
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
    for name, value in files.items():
        if args.output:
            output = args.output / name
            output.parent.mkdir(exist_ok=True)
            output.write_bytes(value.encode())
        else:
            assert (BASE / name).read_bytes() == value.encode(), name
    print(
        f"{len(files)} outputs for {SOURCE[:7]}: 32 curves, 756 omissions, prompts, SQL example and costs."
    )


if __name__ == "__main__":
    main()
