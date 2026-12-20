"""Three comparisons on the same budgeted trial. No material from the evaluator."""

import json
from time import perf_counter_ns

from pairing_preflight import SEEDS
from sqlglot.errors import SqlglotError
from step4_readonly import encode
from t6_freeze import validate_calls
from t6_freeze_access import SessionLimit, limits, require, validate_events, wire_digest
from t82 import Request, Session
from t83_bridge import _rebind, _sources
from t83_client import ClientError
from t83_single import TEXT, obj, unique
from t85 import POLICY, Investigation, grammar, verify
from t85_client import Constrained


def investigate(base, profile, seed):
    trial = Investigation(base)
    row = trial.run(Constrained(profile, trial.options), seed)
    row["profile"] = profile
    return row


def next_action(messages):
    if messages[0]["content"].startswith(POLICY):
        choices = grammar("C", False, messages)["structured_outputs"]["json"]["anyOf"]
        schema = {"anyOf": [v for v in choices if "check" in v["properties"]]}
    else:
        schema = obj(sql=TEXT)
    return {"structured_outputs": {"json": schema}}


def ledger(t, turns, stop, reply):
    row = {
        "stop": stop,
        "turns": turns.copy(),
        "identity": {"first_tokens": turns[0]["prompt_tokens"] if turns else None},
        "trace": t.trace,
        "events": t.access.events,
        "tools": validate_events(t.access.events),
        "result": reply,
    }
    row["usage"] = validate_calls(row) if turns else None
    return row


def comparable(reply):
    """Normalize the actual one-row SQL answer, not the agent's interpretation."""
    require(reply["ok"] and not reply["truncated"], "incomplete")
    (pair,) = reply["rows"]
    require(len(pair) == 2, "two counts expected")
    value = {"removed": pair[0], "added": pair[1]}
    verify("compare", value)
    return value


def fixed_pair(left, right, client, seed):
    """One common proposal. Same paid dependency pages. Execute the first plan only.

    Client is Constrained(profile,next_action) or an offline test double.
    A single model session pays once for the shared proposal and once for B's SQL.
    C has no second model call. No query result can inform the rival plan.
    """
    require(
        seed in SEEDS and not client.turns and left.arm == "B" and right.arm == "C",
        "bad pair",
    )
    b, c = Investigation(left), Investigation(right)
    require(b.public == c.public and b.public.get("version"), "different input")
    history = [
        {
            "role": "system",
            "content": c.messages[0]["content"]
            + " Propose just one relevant check using only the visible task. Do not assume a successful fix.",
        },
        dict(c.messages[1]),
    ]
    start = perf_counter_ns()

    def generate():
        remaining = limits["generated"] - sum(
            x["completion_tokens"] for x in client.turns
        )
        raw = client.complete(history, remaining, seed)
        history.append({"role": "assistant", "content": raw})
        return json.loads(raw, object_pairs_hook=unique)

    def status(error):
        if isinstance(error, ClientError):
            return (
                str(error)
                if str(error)
                in ("context_limit", "generation_truncated", "invalid_message")
                else "service_failure"
            )
        return "unsupported" if not isinstance(error, SessionLimit) else "tool_limit"

    errors = (
        ValueError,
        KeyError,
        TypeError,
        SqlglotError,
        SessionLimit,
        ClientError,
        RecursionError,
    )
    try:
        cmd = generate()
        require(
            type(cmd) is dict and set(cmd) == {"check"} and type(cmd["check"]) is dict,
            "missing proposal",
        )
        q = cmd["check"]
        require(
            set(q) == {"goal", "roster", "proposal", "report"}
            and q["goal"] in ("compare", "release", "audit", "explore"),
            "proposal shape",
        )
        roots = (
            [q["report"]] if q["goal"] == "explore" else [q["report"], q["proposal"]]
        )
        require(all(type(v) is str for v in roots), "file name")
    except errors as e:
        return {
            "common": history,
            "elapsed_ns": perf_counter_ns() - start,
            "diagnostics": client.diagnostics,
            **{t.arm: ledger(t, client.turns, status(e), None) for t in (b, c)},
        }
    shared = client.turns.copy()
    proposal_ns = perf_counter_ns() - start
    access = []
    for t in (b, c):
        before = perf_counter_ns()
        failure = None
        try:
            if q["goal"] == "compare":
                for root in roots:
                    t.closure([root], local=True)
            else:
                t.closure(roots)
        except errors as e:
            failure = status(e)
        if len(t.trace) >= limits["tools"]:
            failure = "tool_limit"
        access.append((failure, perf_counter_ns() - before))
    require(access[0][0] == access[1][0] and b.trace == c.trace, "prefix mismatch")
    common = history.copy()
    prefix = len(b.trace)
    out = {
        "common": common,
        "prefix_reads": prefix,
        "proposal_ns": proposal_ns,
        "diagnostics": client.diagnostics,
    }
    for t, (failure, elapsed) in zip((b, c), access, strict=True):
        before = perf_counter_ns()
        reply = None
        stop = failure or "observed"
        try:
            if not failure:
                if t is b:
                    history = [dict(b.messages[0]), dict(b.messages[1])]
                    history[1]["content"] += (
                        "\nUnverified proposal and paid source observations: "
                        + encode([cmd, *[r["reply"] for r in b.trace]])
                        + "\nImplement that same proposal. Return only one SQL action. For compare return removed and added counts in that order."
                    )
                    chosen = generate()
                    require(
                        type(chosen) is dict and set(chosen) == {"sql"},
                        "one SQL required",
                    )
                    b.messages.append(history[-1])
                    reply = b.action(chosen)
                else:
                    c.messages.append(common[-1])
                    reply = c.action(cmd)
                if not reply["ok"] or reply.get("truncated"):
                    stop = "failed_or_incomplete"
        except errors as e:
            stop = status(e)
        out[t.arm] = ledger(t, client.turns if t is b else shared, stop, reply)
        if q["goal"] == "compare" and stop == "observed":
            # An alternative proof remains visible for manual adjudication.
            try:
                normalized = comparable(t.trace[-1]["reply"])
            except (ValueError, KeyError, TypeError):
                normalized = None
            out[t.arm]["counts"] = normalized
        out[t.arm]["elapsed_ns"] = proposal_ns + elapsed + perf_counter_ns() - before
    out["generator_history"] = history
    return out


def fixed_requests(base, plan, requests):
    """One fresh certified session per plan. Only the next request is revealed."""
    require(
        base.arm == "D"
        and not base.trace
        and not base.bridges
        and base.cert is not None,
        "fresh certified session required",
    )
    cert = base.cert
    require(base.public.get("version") == cert.snapshot.version, "wrong version")
    # Fixed execution starts after binding. Every plan gets the same verified
    # report and artifacts. The open investigation pays for binding separately.
    require(
        not base.indexed
        and cert.file in base._paid()
        and wire_digest(base._paid()[cert.file]) == cert.digest,
        "unverified fixed report",
    )
    sources = _sources(cert.report)

    def execute(tag, sql):
        return base._execute(tag, _rebind(sql, sources))

    session = Session(plan, cert.snapshot, execute)
    for side, goal in requests:
        before = len(base.trace)
        start = perf_counter_ns()
        try:
            answer = session.ask(Request(cert.snapshot.version, side, goal))
            stop = "observed"
        except (SessionLimit, ValueError, SqlglotError):
            answer = None
            stop = "failed_or_incomplete"
        yield {
            "stop": stop,
            "answer": answer,
            "elapsed_ns": perf_counter_ns() - start,
            "reads": len(base.trace) - before,
            "paid_to_date": validate_events(base.access.events),
        }
        if answer is None:
            return
