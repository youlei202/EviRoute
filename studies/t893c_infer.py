"""Run on the model host via stdio. Cache only public actions by position and turn."""

import json
import os
import sys
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from time import perf_counter_ns

PORTS = {"Qwen3.6-27B": 8101, "gpt-oss-120b": 8102}


def post(port, path, body):
    key = Path("run/api_key").read_text().strip()
    conn = HTTPConnection("127.0.0.1", port, timeout=300)
    try:
        conn.request(
            "POST",
            path,
            json.dumps(body, allow_nan=False),
            {"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"http_{response.status}")
        return json.load(response)
    finally:
        conn.close()


def serve(msg):
    payload = msg["body"]
    slot = sha256(msg["slot"].encode()).hexdigest()
    address = sha256(json.dumps(msg, sort_keys=True).encode()).hexdigest()
    dest = Path(__file__).resolve().parent / "replies" / slot
    dest.parent.mkdir(exist_ok=True, mode=0o700)
    if dest.exists():
        result = json.loads(dest.read_bytes())
        if result["address"] != address:
            raise ValueError("changed turn")
        return result
    marker = dest.with_suffix(".started")
    if marker.exists():
        raise ValueError("uncertain previous response")
    model = payload["model"]
    port = PORTS[model]
    start = perf_counter_ns()
    tok = {
        k: payload[k]
        for k in ("model", "messages", "chat_template_kwargs")
        if k in payload
    }
    info = post(port, "/tokenize", {**tok, "add_generation_prompt": True})
    n = info["count"]
    if info["max_model_len"] != 65536 or not 0 < n < 65536:
        raise ValueError("invalid context")
    limit = min(payload["max_tokens"], 65536 - n)
    marker.touch(exist_ok=False)
    data = post(port, "/v1/chat/completions", {**payload, "max_tokens": limit})
    if data["model"] != model:
        raise ValueError("wrong model")
    (choice,) = data["choices"]
    finish = choice["finish_reason"]
    content = choice["message"].get("content")
    if (
        finish != "stop"
        or not isinstance(content, str)
        or "<think>" in content
        or "</think>" in content
    ):
        content = None
    result = {
        "address": address,
        "content": content,
        "finish": finish,
        "count": n,
        "limit": limit,
        "usage": {
            k: data["usage"][k]
            for k in ("prompt_tokens", "completion_tokens", "total_tokens")
        },
        "elapsed_ns": perf_counter_ns() - start,
    }
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, allow_nan=False))
    tmp.replace(dest)
    return result


if __name__ == "__main__":
    os.umask(0o077)
    for line in sys.stdin:
        try:
            answer = serve(json.loads(line))
        except (KeyError, ValueError, TypeError, OSError, HTTPException) as exc:
            answer = {
                "error": str(exc) if type(exc) is ValueError else type(exc).__name__
            }
        print(json.dumps(answer), flush=True)
