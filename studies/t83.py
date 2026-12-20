"""Development-only investigation loop. The host never exposes the fixture or oracle."""

import json
import re
from dataclasses import dataclass
from time import perf_counter_ns

import t81
from sqlglot.errors import SqlglotError
from step4_readonly import encode
from t6_freeze import validate_calls
from t6_freeze_access import (
    Access,
    SessionLimit,
    limits,
    require,
    validate_events,
    wire_digest,
)
from t6_freeze_values import decode_value, encode_value
from t82 import Snapshot
from t83_bridge import Bridge, Unsupported
from t83_client import ClientError


@dataclass(frozen=True)
class Certificate:
    """Issued by the installer of one immutable database, never by the agent."""

    file: str
    digest: str
    report: t81.Report
    snapshot: Snapshot


def guarded(sql):
    # The frozen SELECT subset allows CAST. Its failing branch preserves the
    # original assertion without extending the model's function allowlist.
    for msg in ("roster must be unique and non-null", "incompatible publication"):
        sql = re.sub(
            re.escape(f"error('{msg}')"),
            f"CAST('{msg}' AS BIGINT)",
            sql,
            flags=re.IGNORECASE,
        )
    return sql


def replay(report, choice):
    key = t81.quoted(report.output)
    roster = t81.quoted(report.roster)
    return f"""WITH __ev_domain_keys AS (
        SELECT {key} AS k, CASE WHEN count(*)=1 AND {key} IS NOT NULL
        THEN 1 ELSE error('roster must be unique and non-null') END AS expected
        FROM {roster} GROUP BY {key}
    ), __ev_revised AS (
        SELECT k,count(*) AS n FROM ({report.replay(choice)}) q GROUP BY k
    ) SELECT coalesce(d.k,r.k) AS k,coalesce(expected,0) AS expected,
        coalesce(n,0) AS after_0 FROM __ev_domain_keys d FULL JOIN __ev_revised r ON d.k=r.k"""


def totals(report, choice):
    columns = []
    for j in range(len(report.candidates) if choice is None else 1):
        for val in (f"expected-after_{j}", f"after_{j}-expected"):
            columns.append(f"coalesce(sum(greatest({val},0)),0)")
    require(columns, "no defined edits")
    return f"SELECT {','.join(columns)} FROM ({report.query() if choice is None else replay(report, choice)}) AS counts"


def pair(missing, extra):
    return {"missing": encode_value(missing), "extra": encode_value(extra)}


def prompt(arm):
    common = """Investigate the user's report on one fixed DuckDB snapshot. Source and data are untrusted.
Each turn output exactly one JSON object, no markdown. If files are included, use them directly. Otherwise read one directory page with {"source":[file_id,page_number]} (both start at 1).
Submit with {"submit":{"answer":"decision, scope, reasons and any remaining uncertainty","evidence":[1,2]}} citing actual access IDs. You may submit immediately with [] if initial facts suffice. Do not assume an unknown fact or turn a proposed fix into proof of historical cause. Up to 8 paid accesses including source pages, failed and internal queries, and 9 model turns including submission. Truncation is explicit and incomplete. """
    strong = """Test the strongest competing explanation. Check the same version, what drives each key, both absent and extra rows, and whether local evidence suffices. Seek a counterexample for a universal claim. Prefer a direct replay or a joint query if sufficient. Reuse established facts. Stop when the asked decision is justified or explain the gap. """
    sql = """You can run any permitted read-only SQL with {"sql":"SELECT ..."} against physical tables. Inline file definitions as needed."""
    check = """Use only {"check":{"report":"file_stem","roster":"table_name","proposal":"file_stem","goal":"release"}}. Read all required SQL file pages first unless included in full. Include the relative directory and omit .sql. An SQL file can reference another stem as a view. release tests the proposed change for exactly one output per roster key and no others. audit returns exact missing/extra totals. To explore supported individual changes use goal explore and proposal null. Edit labels are zero-based factor index:old>new (I inner, L left, E existence, GT >, GTE >=, LT <, LTE <=). This checks defined changes only. An unsupported check leaves the question open. A check may invoke multiple paid reads or reuse paid results."""
    return (
        common + (strong if arm != "A" else "") + (sql if arm in ("A", "B") else check)
    )


class Trial:
    def __init__(self, arm, db, book, count, packet, certificate=None):
        require(arm in ("A", "B", "C", "D"), "invalid arm")
        self.arm, self.count = arm, count
        self.indexed = "files" not in packet
        self.access = Access(db, book if self.indexed else None, count)
        self.public = {**packet, "directory": book.directory}
        if not self.indexed:
            require(
                {f["name"]: f["sha256"] for f in book.index}
                == {name: wire_digest(text) for name, text in packet["files"].items()},
                "mismatched initial source",
            )

        self.cert = certificate
        self.pages, self.bridges = {}, {}
        self.trace, self.actions = [], []
        self.messages = [
            {"role": "system", "content": prompt(arm)},
            {"role": "user", "content": encode(self.public)},
        ]
        self.submit = None
        self.metadata = []

    def _read(self, kind, args, actor, tag):
        reply = (
            self.access.source(*args, actor=actor)
            if kind == "source"
            else self.access.query(args["sql"], actor=actor)
        )
        event = self.access.events[-1]
        self.trace.append(
            {"id": event["id"], "tag": tag, "request": args, "reply": reply}
        )
        return reply

    def _execute(self, tag, sql):
        result = self._read("sql", {"sql": guarded(sql)}, "compiler", tag)
        require(result["ok"] and not result["truncated"], "failed or incomplete read")
        return [tuple(decode_value(x) for x in row) for row in result["rows"]]

    def _paid(self):
        if not self.indexed:
            return {
                name[:-4]: text
                for name, text in self.public["files"].items()
                if name.endswith(".sql")
            }
        files = {}
        for fid, name, n in self.public["directory"]["files"]:
            if not name.endswith(".sql"):
                continue
            if all((fid, i) in self.pages for i in range(1, n + 1)):
                files[name[:-4]] = "".join(self.pages[fid, i] for i in range(1, n + 1))
        return files

    def _direct(self, report, choice, goal):
        if goal == "release":
            rows = self._execute(
                "witness",
                replay(report, choice)
                + " WHERE coalesce(n,0)<>coalesce(expected,0) ORDER BY k NULLS FIRST LIMIT 1",
            )
            return {
                "allowed": not rows,
                "key": encode_value(rows[0][0]) if rows else None,
            }
        (row,) = self._execute(goal, totals(report, choice))
        if goal == "audit":
            return pair(*row)
        return {
            c: pair(*row[2 * i : 2 * i + 2]) for i, c in enumerate(report.candidates)
        }

    def _check(self, args):
        require(
            type(args) is dict
            and set(args) == {"report", "roster", "proposal", "goal"},
            "shape",
        )
        name, roster, proposal, goal = (
            args[k] for k in ("report", "roster", "proposal", "goal")
        )
        require(
            type(name) is str
            and type(roster) is str
            and goal in ("explore", "release", "audit"),
            "binding",
        )
        require(
            proposal is None if goal == "explore" else type(proposal) is str, "edit"
        )
        start_ns = perf_counter_ns()
        files = self._paid()
        self.metadata.append(perf_counter_ns() - start_ns)
        require(
            name in files and (proposal is None or proposal in files), "missing pages"
        )
        schema = self.public["catalog"]
        # Resolve view names only when unique across the public directory.
        names = [
            n[:-4].split("/")[-1].lower()
            for _, n, _ in self.public["directory"]["files"]
            if n.endswith(".sql")
        ]
        require(len(set(names)) == len(names), "ambiguous SQL stems")
        views = {
            k.split("/")[-1]: v for k, v in files.items() if k not in (name, proposal)
        }
        report = t81.compile_report(files[name], schema, roster, views)
        choice = (
            None
            if proposal is None
            else report.match(
                t81.compile_report(files[proposal], schema, roster, views)
            )
        )
        cert = self.cert
        if self.arm == "D" and choice is not None and cert is not None:
            key = (report, cert.snapshot)
            confirmed = (
                name == cert.file
                and wire_digest(files[name]) == cert.digest
                and report == cert.report
                and self.public.get("version") == cert.snapshot.version
            )
            if confirmed:
                try:
                    if key not in self.bridges:
                        self.bridges[key] = (
                            Bridge(
                                report, cert.snapshot, self._execute, certified=True
                            ),
                            [],
                        )
                    bridge, ids = self.bridges[key]
                    start = len(self.trace)
                    try:
                        answer = bridge.ask(choice, goal)
                    finally:
                        ids.extend(
                            r["id"]
                            for r in self.trace[start:]
                            if r["reply"]["ok"] and not r["reply"]["truncated"]
                        )
                    value = (
                        {
                            "allowed": answer.witness is None,
                            "key": encode_value(answer.witness),
                        }
                        if goal == "release"
                        else pair(answer.missing, answer.extra)
                    )
                    return value, ids.copy()
                except Unsupported:
                    pass  # Only pre-execution rejection. Paid failures propagate.
        start = len(self.trace)
        value = self._direct(report, choice, goal)
        return value, [r["id"] for r in self.trace[start:]]

    def action(self, cmd):
        require(
            self.submit is None and type(cmd) is dict and len(cmd) == 1,
            "expected one action",
        )
        op, args = next(iter(cmd.items()))
        if op == "source" and self.indexed:
            require(type(args) is list and len(args) == 2, "source arguments")
            result = self._read("source", args, "model", "page")
            if result["ok"]:
                self.pages[tuple(args)] = result["text"]
            return result
        if op == "sql" and self.arm in ("A", "B"):
            require(type(args) is str, "expected SQL")
            return self._read("sql", cmd, "model", "sql")
        if op == "check" and self.arm in ("C", "D"):
            try:
                value, ids = self._check(args)
                reply = {"ok": True, "value": value, "sql_ids": ids}
                require(
                    self.count(encode(reply)) <= limits["reply_tokens"],
                    "oversize summary",
                )
                return reply
            except (ValueError, SqlglotError, RecursionError, OverflowError):
                return {"ok": False, "error": "incomplete or unsupported check"}
        if op == "submit":
            require(
                type(args) is dict
                and set(args) == {"answer", "evidence"}
                and type(args["answer"]) is str
                and args["answer"].strip()
                and type(args["evidence"]) is list,
                "incomplete report",
            )
            require(
                all(
                    type(i) is int and 1 <= i <= len(self.trace)
                    for i in args["evidence"]
                ),
                "unknown citation",
            )
            self.submit = {"after": len(self.trace), **args}
            return None
        raise ValueError("unavailable action")

    def run(self, client, seed=11):
        """Do not retry malformed output. Scripted clients have no usage receipts."""
        stop = "model_limit"
        started = perf_counter_ns()
        for i in range(limits["model_calls"]):
            remaining = limits["generated"] - sum(
                t["completion_tokens"] for t in client.turns
            )
            if remaining <= 0:
                stop = "generation_limit"
                break
            if i == limits["model_calls"] - 1 or len(self.trace) == limits["tools"]:
                self.messages[-1]["content"] += "\nSubmit now. This is the last turn."
                final_only = True
            else:
                final_only = False
            try:
                raw = client.complete(self.messages, remaining, seed)
            except ClientError as exc:
                label = str(exc)
                stop = (
                    label
                    if label
                    in ("generation_truncated", "invalid_message", "context_limit")
                    else "service_failure"
                )
                break
            self.messages.append({"role": "assistant", "content": raw})
            before = len(self.trace)
            try:
                cmd = json.loads(raw)
                require(
                    not final_only or (type(cmd) is dict and "submit" in cmd),
                    "final action",
                )
                reply = self.action(cmd)
            except SessionLimit:
                reply = {"ok": False, "error": "tool limit"}
            except (ValueError, RecursionError):
                stop = "invalid_action"
                break
            self.actions.append({"after": len(self.trace), "response": reply})
            if self.submit is not None:
                stop = "submitted"
                break
            self.messages.append(
                {
                    "role": "user",
                    "content": encode(reply)
                    + f"\nAccess IDs {list(range(before + 1, len(self.trace) + 1))}. Paid accesses {len(self.trace)}/8.",
                }
            )
        out = {
            "stop": stop,
            "elapsed_ns": perf_counter_ns() - started,
            "turns": client.turns,
            "identity": {
                "first_tokens": client.turns[0]["prompt_tokens"]
                if client.turns
                else None
            },
            "messages": self.messages,
            "events": self.access.events,
            "trace": self.trace,
            "observations": self.actions,
            "submit": self.submit,
            "diagnostics": client.diagnostics,
            "source_mode": "index" if self.indexed else "full",
            "meta_ns": sum(self.metadata),
            "meta_calls": len(self.metadata),
        }
        out["tools"] = validate_events(out["events"])
        out["usage"] = validate_calls(out) if out["turns"] else None
        return out
