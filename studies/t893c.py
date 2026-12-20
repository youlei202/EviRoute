"""T8.9.3c public-only paired investigations. No truth or scoring in this path."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from threading import Timer
from time import perf_counter_ns

import duckdb
import sqlglot
import step4_readonly as guard
from step4_tool_smoke import PROFILES
from t6_freeze_access import limits
from t6_freeze_values import clip
from t73_catalog import require
from t73_replay import quote
from t83_audit import CACHE
from t83_client import _ENDPOINTS
from t83_dev import counters
from t83_single import INTEGER, TEXT, obj
from t893b_inputs import ALL, dataset
from t893b_inputs import OUT as PREV
from t893b_model import make_request
from t893c_method import VERSION, Unsupported, explore

OUT = PREV.parent / "t893c"
CASES = tuple(
    f"{kind}.{j}" for kind, n in zip(ALL, (3, 2, 4), strict=True) for j in range(n)
)
ARMS = "ABCD"
SEED = 11
SOURCES = (
    "t893c.py",
    "t893c_infer.py",
    "t893c_method.py",
    "t893c_score.py",
    "t893c_design.md",
    "t893b.py",
    "t893b_inputs.py",
    "t893b_beans.py",
    "t893b_model.py",
    "step4_readonly.py",
    "t6_freeze_values.py",
    "t83_dev.py",
    "step4_tool_smoke.py",
)
TASK = """Investigate the report on the supplied DuckDB 1.4.3 snapshot. The upstream business key has been certified non-null and unique. Every upstream key must occur exactly once in the report. The report preserves the upstream key. Evaluate the current SQL (variant 0) AND each single switch of one ordinary equality INNER JOIN to LEFT JOIN or LEFT JOIN to INNER JOIN in its report join block (variants 1..k in written join order). Change nothing else. Only the physical tables in tables are available. CTEs are local to the report.
For each variant collect one row of three integers (variant, missing, extra). Sum missing copies max(1-m,0) and excess copies max(m-1,0) over ALL upstream keys with output multiplicity m. A passing variant has BOTH counts zero. Use actual data, never guess. You need evidence for ALL variants including the current one and those with zero errors. You may combine several tool results. Cite only successful complete or partial results of this three-column form by their tool IDs (starting at 1), each ID once. No need to repeat the numbers in the final answer.
Submit {"submit":{"decision":...,"valid":[...],"citations":[...]}}. Use keep if 0 passes, otherwise change if any single switch passes, otherwise none. Use unknown for insufficient evidence. In EVERY case list ALL passing positive switch IDs under valid, even when keeping the original. Do not include 0 in valid. Return one JSON action only per turn. You can retry after errors. At most 9 model turns and 8 paid reads. Each result limited to 100 rows, 2048 tokens. Submit promptly once the evidence is complete."""
SQL = """Use {"sql":"..."} for any read-only query over the visible tables, one SELECT per call. WITH, UNION ALL, window functions and composite keys allowed. No external access, recursion or table functions. Each call costs one read. You may split the audit into separate queries, correct errors or try another approach."""
STRONG = """A strong direct plan uses counts over each variant, projecting just the preserved business keys if helpful. Missing = upstream size minus count of distinct output keys. Extra = COUNT(*) minus that same distinct count. Use COUNT(DISTINCT (a,b)) for a composite key. A scalar subquery (SELECT COUNT(*) FROM upstream_table) avoids mixing non-grouped totals with aggregates. Use the real table names. You can combine variants with UNION ALL, or run them separately. Alternatively preaggregate right matches by actual join columns. A match count n contributes n for INNER or greatest(1,n) for LEFT, with no match counted as zero before applying the join rule. Multiply independent contributions per upstream row. Preserve all filters, NULL behavior and grouping in right inputs. Verify names, aliases, key granularity and variant numbering. Read the actual errors and fix your SQL if needed."""
EXPLORE = """Use {"explore":{"target":"report","roster":...,"keys":[...]}} with the upstream table name and ordered business key column names as given. This tool derives and evaluates the current and all single-switch variants. It returns rows of (variant, missing, extra). Each successful request costs two reads, including a fresh roster check. Only this tool and submit are available."""


def setup():
    guard._NODES = guard._NODES | {"tuple", "struct"}
    guard._FUNCTIONS = guard._FUNCTIONS | {"row", "struct_pack"}
    measures = counters(CACHE)
    return lambda x: max(f(x) for f in measures)


def schema(arm, final):
    ints = {"type": "array", "items": INTEGER}
    submit = obj(
        submit=obj(
            decision={"type": "string", "enum": ["keep", "change", "none", "unknown"]},
            valid=ints,
            citations=ints,
        )
    )
    tool = (
        obj(sql=TEXT)
        if arm in "AB"
        else obj(
            explore=obj(target=TEXT, roster=TEXT, keys={"type": "array", "items": TEXT})
        )
    )
    return submit if final else {"anyOf": [tool, submit]}


def digest(data):
    return sha256(
        json.dumps(data, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
        + "\n"
    )
    tmp.replace(path)


@contextmanager
def snapshot(kind):
    with dataset(kind) as (db, tasks, meta):
        if meta["published"]:
            db.execute("DROP TABLE " + quote(meta["published"]))
        yield db, tasks, meta


def public(db, task):
    _, req, tables = make_request(db, task)
    info = json.loads(req["messages"][1]["content"].splitlines()[-1])
    require(
        set(info) == {"upstream", "business_key", "tables", "report_sql"},
        "public fields",
    )
    require(
        set(tables) == {r[0] for r in db.execute("SHOW TABLES").fetchall()},
        "visible data",
    )
    return {"target": "report", **info}


def prompts(info, arm):
    instruction = SQL if arm in "AB" else EXPLORE
    if arm == "B":
        instruction += "\n" + STRONG
    return [
        {"role": "system", "content": TASK + "\n" + instruction},
        {"role": "user", "content": guard.encode(info)},
    ]


def registry():
    sources = {
        s: sha256(Path(__file__).with_name(s).read_bytes()).hexdigest() for s in SOURCES
    }
    entries = {}
    for kind in ALL:
        with snapshot(kind) as (db, tasks, _):
            for case, t in tasks.items():
                info = public(db, t)
                entries[case] = {a: digest(prompts(info, a)) for a in ARMS}
    require(tuple(entries) == CASES and len(entries) == 9, "expected 9 cases")
    return {
        "version": VERSION,
        "sources": sources,
        "inputs": entries,
        "models": {p: [m, PROFILES[m.lower()]] for p, (m, _) in _ENDPOINTS.items()},
        "limits": limits,
        "seed": SEED,
        "positions": 72,
        "seconds": 5,
    }


def register(create=False):
    path = OUT / "registry.json"
    data = registry()
    if create and not path.exists():
        require(not list((OUT / "trials").glob("*.json")), "unregistered traces")
        save(path, data)
    require(json.loads(path.read_bytes()) == data, "different registration")
    return data


def execute(db, t, info, arm, action, count):
    timer = Timer(5, db.interrupt)
    started = perf_counter_ns()
    meter = {"certification": 0, "metadata": 0, "evidence": 0}
    host = {}
    db.execute("BEGIN TRANSACTION READ ONLY")
    try:
        timer.start()
        if arm in "AB":
            meter["evidence"] = 1
            stmt = guard._statement(db, set(info["tables"]), action["sql"])
            cur = db.execute(stmt)
            cols = [x[0] for x in cur.description]
            rows = cur.fetchmany(101)
        else:
            output = explore(
                db,
                action["explore"],
                target=info["target"],
                text=t.text,
                roster=t.roster,
                keys=t.keys,
                arm=arm,
            )
            meter = output["accesses"]
            host = {k: output[k] for k in ("sql", "plan", "labels")}
            cols = ["variant", "missing", "extra"]
            rows = output["rows"]
        reply = clip(cols, rows, count)
    except (
        duckdb.Error,
        guard._Rejected,
        sqlglot.errors.SqlglotError,
        ValueError,
    ) as exc:
        if isinstance(exc, Unsupported):
            meter = exc.accesses
        reply = {"ok": False, "error": str(exc)[:400]}
    finally:
        timer.cancel()
        timer.join()
        db.rollback()
    return {
        "reply": reply,
        "host": host,
        "meter": meter,
        "paid": max(1, meter["certification"] + meter["evidence"]),
        "db_ns": perf_counter_ns() - started,
    }


def parse(content, arm, final):
    if not content:
        return None
    try:
        a = json.loads(content)
    except (TypeError, ValueError):
        return None
    if type(a) is not dict or len(a) != 1:
        return None
    if type(a.get("submit")) is dict:
        return a
    if final:
        return None
    if arm in "AB" and type(a.get("sql")) is str:
        return a
    if arm in "CD" and type(a.get("explore")) is dict:
        return a
    return None


def trial(db, task, case, arm, profile, call, count, reg):
    model = _ENDPOINTS[profile][0]
    info = public(db, task)
    messages = prompts(info, arm)
    require(digest(messages) == reg["inputs"][case][arm], "changed input")
    steps = []
    slot = f"{profile}-{case}-{arm}"
    left = limits["generated"]
    reads = limits["tools"]
    ident = 0
    for i in range(limits["model_calls"]):
        if left <= 0:
            break
        final = i == limits["model_calls"] - 1 or reads < (1 if arm in "AB" else 2)
        body = dict(
            PROFILES[model.lower()],
            model=model,
            messages=messages,
            seed=SEED,
            max_tokens=min(limits["per_turn"], left),
            structured_outputs={"json": schema(arm, final)},
        )
        msg = {"slot": f"{slot}-{i}", "body": body}
        result = call(msg)
        require(result["address"] == digest(msg), "wrong receipt")
        u = result["usage"]
        p, n = u["prompt_tokens"], u["completion_tokens"]
        require(
            type(p) is int
            and type(n) is int
            and p > 0
            and 0 <= n <= result["limit"] <= body["max_tokens"]
            and p + n == u["total_tokens"]
            and p + result["limit"] <= limits["context"],
            "invalid usage",
        )
        left -= n
        content = result["content"]
        action = parse(content, arm, final)
        step = {"action": action, "model": result}
        steps.append(step)
        if action and "submit" in action:
            break
        if action:
            ident += 1
            step.update(id=ident, **execute(db, task, info, arm, action, count))
            reads -= step["paid"]
            require(reads >= 0, "over budget")
            note = {"id": ident, "result": step["reply"]}
        else:
            note = {
                "error": "Invalid or truncated action. Answer concisely, one JSON action."
            }
        note.update(reads_left=reads, turns_left=limits["model_calls"] - i - 1)
        if reads < (1 if arm in "AB" else 2) or i == limits["model_calls"] - 2:
            note["instruction"] = "Submit now."
        messages.extend(
            [
                {"role": "assistant", "content": content or "{}"},
                {"role": "user", "content": guard.encode(note)},
            ]
        )
    return {
        "slot": slot,
        "case": case,
        "arm": arm,
        "profile": profile,
        "steps": steps,
        "paid": limits["tools"] - reads,
        "generated": limits["generated"] - left,
        "registration": digest(reg),
    }


@contextmanager
def connection():
    proc = subprocess.Popen(
        [
            "ssh",
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=15",
            "-o",
            "ServerAliveInterval=20",
            "-p",
            os.environ["EVIROUTE_SSH_PORT"],
            os.environ["EVIROUTE_SSH_TARGET"],
            "cd ~/EviRoute && .venv/bin/python -u -B run/t893c/infer.py",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )

    def call(msg):
        print(json.dumps(msg, allow_nan=False), file=proc.stdin, flush=True)
        line = proc.stdout.readline()
        require(bool(line), "lost connection")
        response = json.loads(line)
        require("error" not in response, str(response.get("error")))
        return response

    try:
        yield call
    finally:
        proc.stdin.close()
        proc.stdout.close()
        proc.wait(timeout=30)


def collect():
    reg = register()
    count = setup()

    def lane(profile, lane_id):
        with connection() as call:
            for kind in ALL:
                with snapshot(kind) as (db, tasks, meta):
                    for case, task in tasks.items():
                        for j, arm in enumerate(ARMS):
                            if (j + CASES.index(case)) % 2 != lane_id:
                                continue
                            path = OUT / "trials" / f"{profile}-{case}-{arm}.json"
                            if path.exists():
                                require(
                                    json.loads(path.read_bytes())["registration"]
                                    == digest(reg),
                                    "unexpected record",
                                )
                                continue
                            row = trial(db, task, case, arm, profile, call, count, reg)
                            row["setup"] = {k: meta[k] for k in ("load_ns", "cert_ns")}
                            save(path, row)
                            print(
                                row["slot"],
                                len(row["steps"]),
                                row["paid"],
                                row["generated"],
                                flush=True,
                            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(lane, p, i) for p in _ENDPOINTS for i in range(2)]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    if sys.argv[1:] == ["register"]:
        print(digest(register(True)))
    elif sys.argv[1:] == ["collect"]:
        collect()
    else:
        raise SystemExit("expected register or collect")
