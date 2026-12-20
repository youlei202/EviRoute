"""Check a local OpenAI-compatible tool round trip on an in-memory SQL fixture.

Set EVIROUTE_API_KEY, then run:
python3 studies/step4_tool_smoke.py --port 8100 --model Qwen3-8B
"""

import argparse
import json
import os
import sqlite3
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from time import monotonic

PROFILES = {
    "qwen3-8b": {
        "temperature": 0,
        "chat_template_kwargs": {"enable_thinking": False},
        "max_tokens": 2048,
    },
    "qwen3.6-27b": {
        "temperature": 0.6,
        "top_p": 0.95,
        "top_k": 20,
        "chat_template_kwargs": {"enable_thinking": True},
        "max_tokens": 8192,
    },
    "gpt-oss-120b": {
        "temperature": 1.0,
        "top_p": 1.0,
        "reasoning_effort": "medium",
        "max_tokens": 8192,
    },
}
TOOL = {
    "type": "function",
    "function": {
        "name": "get_job_value",
        "description": "Read the recorded integer value of one job.",
        "parameters": {
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
}


class CheckFailed(Exception):
    """A fixed diagnostic label, never arbitrary response text."""


def chat(port, body, turns):
    key = os.environ.get("EVIROUTE_API_KEY")
    if not key:
        raise CheckFailed("missing_api_key")
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    start = monotonic()
    # A direct connection ignores proxy settings and never follows redirects.
    with closing(HTTPConnection("127.0.0.1", port, timeout=300)) as connection:
        connection.request("POST", "/v1/chat/completions", json.dumps(body), headers)
        response = connection.getresponse()
        if response.status != 200:
            raise CheckFailed(f"http_{response.status}")
        data = json.load(response)
    choice = data["choices"][0]
    usage = data.get("usage") or {}
    metrics = {"elapsed_seconds": round(monotonic() - start, 3)}
    for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
        if isinstance(usage.get(field), int):
            metrics[field] = usage[field]
    turns.append(metrics)
    if choice.get("finish_reason") == "length":
        raise CheckFailed("generation_truncated")
    return choice["message"]


def run(port, model, report):
    profile = PROFILES.get(model.rsplit("/", 1)[-1].lower())
    if not profile:
        raise CheckFailed("unknown_model")
    prompt = (
        "Call get_job_value exactly once for job_id run-17. "
        "Then reply with just the returned integer, digits only."
    )
    messages = [{"role": "user", "content": prompt}]
    body = {
        "model": model,
        "messages": messages,
        "tools": [TOOL],
        "tool_choice": "auto",
        "seed": 11,
        **profile,
    }
    first = chat(port, body, report["turns"])
    calls = first.get("tool_calls") or []
    if len(calls) != 1:
        raise CheckFailed("expected_one_tool_call")
    call = calls[0]
    if (
        call.get("type") != "function"
        or not isinstance(call.get("id"), str)
        or not call["id"]
    ):
        raise CheckFailed("invalid_tool_call")
    fn = call["function"]
    if fn["name"] != TOOL["function"]["name"]:
        raise CheckFailed("wrong_tool")
    try:
        args = json.loads(fn["arguments"])
    except (ValueError, TypeError) as exc:
        raise CheckFailed("invalid_argument_json") from exc
    if args != {"job_id": "run-17"}:
        raise CheckFailed("wrong_arguments")

    if report.get("engine") == "duckdb":
        import duckdb

        conn = duckdb.connect(":memory:", config={"threads": 1})
    else:
        conn = sqlite3.connect(":memory:")
    with closing(conn) as db:
        db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY, value INTEGER)")
        db.execute("INSERT INTO jobs VALUES ('run-17', 614239), ('run-18', 720)")
        value = db.execute(
            "SELECT value FROM jobs WHERE id = ?", (args["job_id"],)
        ).fetchone()[0]
    report["tool_calls"] = 1
    # Forward only the protocol fields needed to associate the tool result.
    replay = {
        "id": call["id"],
        "type": "function",
        "function": {"name": fn["name"], "arguments": json.dumps(args)},
    }
    messages.append({"role": "assistant", "content": "", "tool_calls": [replay]})
    messages.append(
        {
            "role": "tool",
            "tool_call_id": call["id"],
            "content": json.dumps({"value": value}),
        }
    )
    answer = chat(port, body, report["turns"])
    if answer.get("tool_calls"):
        raise CheckFailed("unexpected_extra_tool_call")
    if (answer.get("content") or "").strip() != str(value):
        raise CheckFailed("wrong_final_value")
    report["ok"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--model", required=True)
    parser.add_argument("--engine", choices=("sqlite", "duckdb"), default="sqlite")
    args = parser.parse_args()
    report = {
        "model": args.model,
        "engine": args.engine,
        "ok": False,
        "turns": [],
        "tool_calls": 0,
    }
    try:
        if not 1 <= args.port <= 65535:
            raise CheckFailed("invalid_port")
        run(args.port, args.model, report)
    except CheckFailed as exc:
        report["error"] = str(exc)
    except (
        HTTPException,
        OSError,
        sqlite3.Error,
        AttributeError,
        KeyError,
        IndexError,
        TypeError,
        ValueError,
    ) as exc:
        report["error"] = type(exc).__name__
    print(json.dumps(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
