"""Development adapter for one investigation on a fixed local vLLM deployment.

Each arm gets the same profile, seed and budgets. Estimate the next prompt with
the serving tokenizer before sending the request, then charge the actual usage.
This assumes a trusted loopback service using the named model and template. A
different response model, an estimate that would oversubscribe context, or an
inconsistent receipt invalidates the run. A truncated answer still costs tokens.
Never retry an uncertain request or turn missing usage into zero.
"""

import json
import os
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from time import perf_counter_ns

from pairing_preflight import SEEDS
from step4_tool_smoke import PROFILES
from t6_freeze_access import bounded, limits, wire_digest

_ENDPOINTS = {"q36": ("Qwen3.6-27B", 8101), "oss": ("gpt-oss-120b", 8102)}
_USAGE = ("prompt_tokens", "completion_tokens", "total_tokens")


class ClientError(RuntimeError):
    """A fixed failure label safe to include in the experiment log."""


def _digest(value):
    return wire_digest(
        json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    )


def _post(port, path, body):
    key = os.environ.get("EVIROUTE_API_KEY")
    if not key or not key.isascii() or not key.isprintable() or key.strip() != key:
        raise ClientError("missing_or_invalid_key")
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    try:
        with closing(HTTPConnection("127.0.0.1", port, timeout=300)) as connection:
            connection.request("POST", path, json.dumps(body, allow_nan=False), headers)
            response = connection.getresponse()
            if response.status != 200:
                raise ClientError(f"http_{response.status}")
            data = json.load(response)
    except (OSError, HTTPException, ValueError, RecursionError):
        raise ClientError("service_failure") from None
    if type(data) is not dict:
        raise ClientError("invalid_response")
    return data


def _receipt(data, turn, record):
    usage = data.get("usage")
    if type(usage) is not dict:
        raise ClientError("missing_usage")
    p, n, total = (usage.get(k) for k in _USAGE)
    if not all(bounded(k) for k in (p, n, total)):
        raise ClientError("invalid_usage")
    record.update(
        prompt_tokens=p,
        completion_tokens=n,
        total_tokens=total,
        prompt_delta=p - record["tokenized_prompt"],
    )
    if (
        p == 0
        or p + n != total
        or n > turn["generation_limit"]
        or p + turn["generation_limit"] > limits["context"]
    ):
        raise ClientError("invalid_usage")
    try:
        turn.update(
            reply=_digest(data),
            prompt_tokens=p,
            completion_tokens=n,
            total_tokens=total,
        )
    except (ValueError, RecursionError):
        raise ClientError("invalid_response") from None


def _content(data, model):
    if data.get("model") != model:
        raise ClientError("unexpected_model")
    choices = data.get("choices")
    if type(choices) is not list or len(choices) != 1 or type(choices[0]) is not dict:
        raise ClientError("invalid_choices")
    choice = choices[0]
    if choice.get("finish_reason") == "length":
        raise ClientError("generation_truncated")
    message = choice.get("message")
    if (
        choice.get("finish_reason") != "stop"
        or type(message) is not dict
        or message.get("role") != "assistant"
        or message.get("tool_calls")
        or type(message.get("content")) is not str
    ):
        raise ClientError("invalid_message")
    return message["content"]


class Live:
    """One per trial. Only the host sees usage, timing and diagnostics."""

    def __init__(self, profile, port=None):
        if type(profile) is not str or profile not in _ENDPOINTS:
            raise ClientError("invalid_profile")
        _, expected = _ENDPOINTS[profile]
        if port is not None and (type(port) is not int or port != expected):
            raise ClientError("invalid_port")
        self._profile = profile
        self._seed = None
        self.turns = []
        self.diagnostics = []

    @property
    def model(self):
        return _ENDPOINTS[self._profile][0]

    def complete(self, messages, remaining, seed):
        """Return the assistant's raw content for the common action parser."""
        if self.diagnostics and self.diagnostics[-1]["error"]:
            raise ClientError("trial_stopped")
        if type(seed) is not int or seed not in SEEDS or self._seed not in (None, seed):
            raise ClientError("invalid_seed")
        if len(self.turns) >= limits["model_calls"]:
            raise ClientError("model_call_limit")
        if not bounded(remaining) or remaining == 0:
            raise ClientError("generation_limit")
        available = limits["generated"] - sum(
            t["completion_tokens"] for t in self.turns
        )
        if available <= 0:
            raise ClientError("generation_limit")
        if (
            type(messages) is not list
            or not messages
            or any(
                type(m) is not dict
                or m.keys() != {"role", "content"}
                or m["role"] not in ("user", "system", "assistant")
                or type(m["content"]) is not str
                for m in messages
            )
        ):
            raise ClientError("invalid_messages")

        self._seed = seed
        record = {"error": None}
        self.diagnostics.append(record)
        start = perf_counter_ns()
        turn = None
        try:
            model, port = _ENDPOINTS[self._profile]
            args = {"model": model, "messages": messages}
            profile = PROFILES[model.lower()]
            params = {**args, "add_generation_prompt": True}
            if "chat_template_kwargs" in profile:
                params["chat_template_kwargs"] = profile["chat_template_kwargs"]
            estimate = _post(port, "/tokenize", params)
            p = estimate.get("count")
            if (
                type(estimate.get("max_model_len")) is not int
                or estimate["max_model_len"] != limits["context"]
                or not bounded(p)
                or not p
            ):
                raise ClientError("invalid_tokenizer")
            record["tokenized_prompt"] = p
            limit = min(remaining, available, limits["per_turn"], limits["context"] - p)
            if limit <= 0:
                raise ClientError("context_limit")
            payload = {**args, **profile, "seed": seed, "max_tokens": limit}
            turn = {
                "request": _digest(payload),
                "reply": None,
                "generation_limit": limit,
                **dict.fromkeys(_USAGE),
            }
            self.turns.append(turn)
            data = _post(port, "/v1/chat/completions", payload)
            _receipt(data, turn, record)
            return _content(data, model)
        except ClientError as exc:
            record["error"] = str(exc)
            raise
        finally:
            record["elapsed_ns"] = perf_counter_ns() - start
            if turn is not None:
                turn["elapsed_ns"] = record["elapsed_ns"]
