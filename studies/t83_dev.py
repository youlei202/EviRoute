"""Only synthetic T8 development inputs. Never load held-out packets or trajectories."""

import argparse
import json
import math
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

import balance_other
import t81
import t81_check
import t81_fixtures
import t82
import t82_fixture
import t82_run
from pairing_preflight import ARMS, MODELS, TOKENIZER_HASH
from step4_model_inventory import MODELS as REVISIONS
from step4_readonly import encode
from t6_freeze_access import (
    Access,
    Book,
    SessionLimit,
    limits,
    require,
    validate_events,
    wire_digest,
)
from t6_freeze_values import ReadOnly, decode_value
from t83 import Certificate, Trial, prompt
from t83_client import Live

ORIGINAL = "SELECT p.k FROM p INNER JOIN x ON x.k=p.k INNER JOIN y ON y.k=p.k"
FILES = {
    "report.sql": ORIGINAL,
    **{
        f"alt_{s}.sql": ORIGINAL.replace("INNER JOIN " + s, "SEMI JOIN " + s)
        for s in "xy"
    },
}
CONTRACT = "On this snapshot require exactly one output per roster key, and zero outputs for other keys. Count copies, not distinct violations."


def counters(root):
    counts = []
    from tokenizers import Tokenizer

    for name in MODELS:
        repo = next(r for r in REVISIONS if r.endswith("/" + name))
        path = (
            root
            / ("models--" + repo.replace("/", "--"))
            / "snapshots"
            / REVISIONS[repo][0]
            / "tokenizer.json"
        )
        require(
            sha256(path.read_bytes()).hexdigest() == TOKENIZER_HASH[name],
            "wrong tokenizer",
        )
        tok = Tokenizer.from_file(str(path))
        counts.append(
            lambda text, t=tok: len(t.encode(text, add_special_tokens=False).ids)
        )
    return counts


class Script:
    """Explicitly no inference, estimates or usage records."""

    def __init__(self, actions):
        self.actions = iter(actions)
        self.turns = []
        self.diagnostics = []

    def complete(self, messages, remaining, seed):
        return encode(next(self.actions))


def read(directory, name):
    fid, _, n = next(row for row in directory["files"] if row[1] == name + ".sql")
    return [{"source": [fid, p]} for p in range(1, n + 1)]


def check(proposal=None, goal="explore", roster="roster"):
    return {
        "check": {
            "report": "report",
            "roster": roster,
            "proposal": proposal,
            "goal": goal,
        }
    }


def returns_cases():
    for variant in balance_other.CASES:
        yield {
            "name": variant,
            "views": balance_other.initial()["files"],
            "sql": "SELECT receipt_no FROM routed_returns",
            "roster": "roster",
            "returns": variant,
        }


def install_case(con, case):
    if "returns" in case:
        balance_other.setup(con, case["returns"])
        con.execute("CREATE TABLE roster AS SELECT receipt_no FROM signed_book")
    else:
        con.execute(case["setup"])


@contextmanager
def trial(arm, counts, *, batch=None, case=None, full=False):
    require((batch is None) != (case is None), "one fixture required")
    packet = {}
    cert = None
    if batch is not None:
        files = FILES
        packet["task"] = (
            "Check report.sql against roster. Decide whether alt_x.sql is safe to release. Give a violating key if unsafe."
        )
        packet["contract"] = (
            CONTRACT
            + " Table p is identical to roster. receipt gives the same-batch xn and yn counts for its key in x and y. If present, publication is the full original report count m per key."
        )
    else:
        files = {
            "report.sql": case["sql"],
            **{k + ".sql": v for k, v in case["views"].items()},
        }
        packet["task"] = (
            "The report has a membership alert. Investigate report.sql. Which single join changes, if any, restore compliance? Give the remaining missing and extra counts for each alternative. Allowed changes are INNER to LEFT or SEMI, and LEFT to INNER."
        )
        if "returns" in case:
            packet["task"] = (
                "For report.sql, measure missing and extra copies after each single INNER to LEFT or SEMI edit or strict to inclusive threshold edit on the report path."
            )
        packet["contract"] = (
            CONTRACT + " The complete roster is " + case["roster"] + "."
        )
        packet["version"] = wire_digest(
            case["name"] + case.get("setup", "") + encode(files)
        )

    if full:
        packet["files"] = files

    def setup(con):
        nonlocal cert
        if batch is not None:
            meta, _ = t82_run.inputs(con, batch)
            con.execute("CREATE TABLE roster AS SELECT k FROM p")
            packet.update(
                version=meta.version, estimated_xy=meta.sizes, publication=meta.access
            )
            # This installer has exactly the upstream schema, ordered x/y
            # factors and immutable sources it certifies. No agent input here.
            cert = Certificate(
                "report",
                wire_digest(ORIGINAL),
                t81.compile_report(ORIGINAL, t81.catalog(con), "roster"),
                meta,
            )
        else:
            install_case(con, case)
        packet["catalog"] = t81.catalog(con)

    def count(text):
        return max(c(text) for c in counts)

    with ReadOnly(setup, count) as db:
        yield Trial(arm, db, Book(files, counts), count, packet, cert)


def verify_trace(row):
    events = row["events"]
    require(len(events) == len(row["trace"]), "lost read")
    for event, entry in zip(events, row["trace"], strict=True):
        req = entry["request"]
        if event["kind"] == "source":
            req = {"file": req[0], "page": req[1]}
        require(
            event["id"] == entry["id"]
            and event["request_sha256"] == wire_digest(encode(req))
            and event["reply_sha256"] == wire_digest(encode(entry["reply"])),
            "changed evidence",
        )


def checkpoints(row):
    # Save observations only when returned to the model. Keep the final report
    # separate for the later Y pass. No extrapolation to earlier checkpoints.
    return {
        str(n): {
            "available": min(n, len(row["events"])),
            "observations": [
                a
                for a in row["observations"]
                if a["after"] <= n and a["response"] is not None
            ],
            "report": row["submit"]
            if row["submit"] and row["submit"]["after"] <= n
            else None,
        }
        for n in (0, 1, 2, 4, 8)
    }


END = {"submit": {"answer": "Scripted protocol check only.", "evidence": []}}


def sequence(t, judge):
    directory = t.public["directory"]
    commands = read(directory, "report")
    positions = []
    for i, (side, goal) in enumerate(t82_run.QUESTIONS):
        if i < 2:
            commands += read(directory, "alt_" + side)
        positions.append(len(commands))
        commands.append(
            {"sql": t82.direct_sql(side, goal)}
            if t.arm in "AB"
            else check("alt_" + side, goal)
        )
    out = t.run(Script(commands + [END]))
    verify_trace(out)
    require(out["stop"] == "submitted" and out["usage"] is None, "control loop failed")
    require(sum(1 for r in out["trace"] if r["tag"] == "page") == 3, "source count")
    require(checkpoints(out)["4"]["report"] is None, "backdated report")
    for idx, (side, goal) in zip(positions, t82_run.QUESTIONS, strict=True):
        observation = out["observations"][idx]
        reply = observation["response"]
        require(
            reply["ok"] and not reply.get("truncated"),
            f"failed {t.arm} {side} {goal} {out['trace'][-1]['reply']}",
        )
        if t.arm in "AB":
            rows = [tuple(map(decode_value, r)) for r in reply["rows"]]
            answer = (
                t82.Answer(*rows[0])
                if goal == "audit"
                else (t82.Answer(rows[0][0]) if rows else t82.Answer(None, 0, 0))
            )
        else:
            v = reply["value"]
            require(
                reply["sql_ids"]
                and all(
                    i <= observation["after"]
                    and out["events"][i - 1]["kind"] == "sql"
                    and out["events"][i - 1]["ok"]
                    for i in reply["sql_ids"]
                ),
                "missing paid SQL",
            )
            if goal == "release":
                require(v["allowed"] == (v["key"] is None), "invalid release")
                answer = (
                    t82.Answer(None, 0, 0) if v["allowed"] else t82.Answer(v["key"])
                )
            else:
                counts = (v["missing"], v["extra"])
                # Audit protocol asks only for counts. Use the independent
                # per-side count check rather than inventing a witness.
                require(counts == judge[side], "wrong audit")
                continue
        if goal == "audit":
            require((answer.missing, answer.extra) == judge[side], "wrong SQL totals")
        else:
            judge["validate"](t82.Request(t.public["version"], side, goal), answer)
    return {
        "source": out["tools"]["source"],
        "sql": out["tools"]["sql"],
        "failed": out["tools"]["failed"],
        "tags": [r["tag"] for r in out["trace"] if r["tag"] != "page"],
        "reads_at_answer": [out["observations"][p]["after"] for p in positions],
    }


def verify_batch(batch, counts):
    with t82_run.connection() as con:
        t82_fixture.install(con, *batch)
        t82_fixture.verify(con, *batch)
    judge = {
        s: (sum(v == 0 for v in bag.values()), sum(max(v - 1, 0) for v in bag.values()))
        for s, bag in t82_fixture.oracle(*batch[:3]).items()
    }
    judge["validate"] = t82_run.evaluator(batch)
    rows = {}
    packets = set()
    for arm in ARMS:
        with trial(arm, counts, batch=batch) as t:
            packets.add(encode(t.public))
            rows[arm] = sequence(t, judge)
    require(len(packets) == 1, "unpaired inputs")
    return {"batch": batch, "arms": rows}


def verify_case(case, counts):
    with t81_check.connect() as con:
        install_case(con, case)
        expected = t81_check.exercise(
            con, case["sql"], case["views"], case["roster"], False
        )["candidates"]
    want = {
        c: {"missing": v["missing"]["after"], "extra": v["excess"]["after"]}
        for c, v in expected.items()
    }
    for arm in "CD":
        with trial(arm, counts, case=case) as t:
            commands = [
                {"source": [fid, i]}
                for fid, _, n in t.public["directory"]["files"]
                for i in range(1, n + 1)
            ]
            out = t.run(Script(commands + [check(roster=case["roster"]), END]))
            verify_trace(out)
            value = out["observations"][-2]["response"]
            require(
                value.get("value") == want and out["tools"]["sql"] == 1,
                f"exploration disagrees {case['name']} {value} {out['trace'][-1]['reply']}",
            )
    return {
        "case": case["name"],
        "edits": len(want),
        "source": len(commands),
        "answers": want,
    }


def transport(counts):
    """Check the low-level tool API only. These probes are never model actions."""

    def count(text):
        return max(c(text) for c in counts)

    text = "SELECT 1 AS k\n" + "-- 文本与表情🌍 / token budgets\n" * 800
    book = Book({"src/a.sql": text}, counts)
    n = book.directory["files"][0][2]
    wires = [book.page(1, i) for i in range(1, n + 1)]
    require(n > 1 and "".join(w["text"] for w in wires) == text, "split source")
    maxima = {
        m: max(c(encode(w)) for w in wires) for m, c in zip(MODELS, counts, strict=True)
    }
    require(max(maxima.values()) <= limits["reply_tokens"], "oversize page")
    stats = {}
    for arm in ARMS:
        actor = "model" if arm in "AB" else "compiler"
        with ReadOnly(lambda con: None, count) as db:
            tools = Access(db, book, count)
            first = tools.source(1, 1)
            require(first == tools.source(1, 1, actor=actor), "repeat")
            require(not tools.source(1, 0)["ok"], "invalid page")
            v = tools.query(
                "SELECT 'NaN'::DOUBLE n, '-Infinity'::DOUBLE f, 'NaN' s, NULL z, 9007199254740993::BIGINT b",
                actor=actor,
            )
            nan, inf, literal, null, big = map(decode_value, v["rows"][0])
            require(
                math.isnan(nan)
                and inf == -math.inf
                and literal == "NaN"
                and null is None
                and big == 9007199254740993,
                "typed results",
            )
            require(
                not tools.query("SELECT * FROM absent", actor=actor)["ok"],
                "missing relation",
            )
            bigcell = tools.query("SELECT '" + "a b " * 3000 + "' AS val", actor=actor)
            require(
                bigcell["ok"] and bigcell["truncated"] and not bigcell["rows"],
                "lost truncation marker",
            )
            require(tools.query("SELECT 1 AS k", actor=actor)["ok"], "seventh access")
            require(tools.query("SELECT 2 AS k", actor=actor)["ok"], "eighth access")
            try:
                tools.source(1, 1)
            except SessionLimit:
                pass
            else:
                raise ValueError("ninth read")
            bill = validate_events(tools.events)
            del bill["tool_ns"]
            stats[arm] = bill
    require(all(v == stats["A"] for v in stats.values()), "transport asymmetry")
    return {"pages": n, "max_tokens": maxima, "per_arm": stats, "ninth_denied": True}


def full_input(counts):
    """Give all arms identical initial files. No tool has to buy them again."""
    packets = set()
    for arm in ARMS:
        with trial(arm, counts, batch=(1024, "x", "far", "ready"), full=True) as t:
            packets.add(encode(t.public))
            cmd = (
                {"sql": t82.direct_sql("x", "audit")}
                if arm in "AB"
                else check("alt_x", "audit")
            )
            row = t.run(Script([cmd, END]))
            verify_trace(row)
            reply = row["observations"][0]["response"]
            require(
                reply["ok"]
                and row["tools"]["source"] == 0
                and row["tools"]["sql"] == 1,
                "full packet",
            )
            if arm in "AB":
                require(reply["rows"][0][1:] == [0, 1], "direct audit")
            else:
                require(reply["value"] == {"missing": 0, "extra": 1}, "compiled audit")
    require(len(packets) == 1, "different initial files")
    return {"arms": list(ARMS), "sql_per_arm": 1, "pages_per_arm": 0}


def public_scope():
    # Only a previously released structural inventory. Do not fetch source,
    # compile a candidate or infer that a reference roster exists.
    path = Path(__file__).resolve().parents[1] / "results/studies/t74/scope.json"
    raw = path.read_bytes()
    data = json.loads(raw)
    rows = list(data["models"].values())
    require(len(rows) == 61 and data["admitted_tasks"] == 0, "review scope changed")

    def group(items):
        flags = [
            (
                any(
                    r["operators"].get(k, 0)
                    for k in ("count", "other_aggregate", "group", "window")
                ),
                r["reachable_upstream"] + 2 > limits["tools"],
            )
            for r in items
        ]
        return {
            "n": len(items),
            "local_group_aggregate_or_window": sum(a for a, b in flags),
            "over_if_read_all_then_query": sum(b for a, b in flags),
            "both": sum(a and b for a, b in flags),
            "single_key_check": sum(r["single_key_check"] for r in items),
        }

    return {
        "inventory_sha256": sha256(raw).hexdigest(),
        "all": group(rows),
        "priority": group([r for r in rows if r["panel"] == "structural"]),
        "followup": group([r for r in rows if r["followup"]]),
        "admitted_tasks": data["admitted_tasks"],
    }


def controls(counts):
    cases = [verify_case(c, counts) for c in t81_fixtures.cases()]
    returns = [verify_case(c, counts) for c in returns_cases()]
    batches = [verify_batch(b, counts) for b in t82_run.BATCHES]
    usage = {}
    for a in ARMS:
        rows = [b["arms"][a] for b in batches]
        usage[a] = {k: sum(row[k] for row in rows) for k in ("source", "sql", "failed")}
        usage[a]["first_sql"] = sum(row["reads_at_answer"][0] - 2 for row in rows)

    return {
        "kind": "scripted development interface only",
        "model_calls": 0,
        "held_out": 0,
        "transport": transport(counts),
        "full": full_input(counts),
        "scope": public_scope(),
        "rubric": "F and Y ungraded",
        "limits": limits,
        "tokenizers": TOKENIZER_HASH,
        "prompts": {a: wire_digest(prompt(a)) for a in ARMS},
        "cases": cases,
        "returns": returns,
        "batches": batches,
        "tools": usage,
    }


def live(profile, counts, outdir):
    # Fixed synthetic development inputs. Full and index versions are paired.
    outdir.mkdir(parents=True, exist_ok=False)
    for name, args in [
        ("views", {"case": t81_fixtures.cases()[4]}),
        ("proposal", {"batch": (1024, "x", "far", "ready")}),
        ("full", {"batch": (1024, "x", "far", "ready"), "full": True}),
    ]:
        for arm in ARMS:
            client = Live(profile)
            with trial(arm, counts, **args) as t:
                row = t.run(client, 11)
                row.update(
                    profile=profile,
                    arm=arm,
                    seed=11,
                    checkpoints=checkpoints(row),
                    kind="development",
                )
                (outdir / f"{name}-{arm}.json").write_text(encode(row) + "\n")
                verify_trace(row)
                print(name, arm, row["stop"], flush=True)
                if row["stop"] == "service_failure":
                    raise SystemExit("service error recorded; later slots unrun")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--tokenizers",
        type=Path,
        default=Path.home() / ".cache/eviroute/t83/tokenizers",
    )
    parser.add_argument("--live", choices=["q36", "oss"])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    counts = counters(args.tokenizers)
    if args.live:
        require(args.output is not None, "provide fresh output directory")
        live(args.live, counts, args.output)
    else:
        result = controls(counts)
        text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text)
        print(
            len(result["batches"]),
            sum(row["edits"] for row in result["cases"]),
            result["tools"],
        )
