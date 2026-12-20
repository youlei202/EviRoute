"""Single-action vLLM transport. Preserve the T8.3 client and its seed-11 lock."""

from time import perf_counter_ns

import t83_client
from pairing_preflight import SEEDS
from step4_tool_smoke import PROFILES
from t6_freeze_access import bounded, limits, require
from t83_client import _ENDPOINTS, ClientError, Live, _content, _digest, _receipt


class Constrained(Live):
    """One HTTP request with a grammar, under the original limits and receipt checks."""

    def __init__(self, profile, build_options):
        super().__init__(profile)
        self.build_options = build_options

    def complete(self, messages, remaining, seed):
        require(
            type(seed) is int
            and seed in SEEDS
            and self._seed in (None, seed)
            and len(self.diagnostics) < limits["model_calls"],
            "protocol budget",
        )
        require(
            not self.diagnostics or not self.diagnostics[-1]["error"], "terminal error"
        )
        available = limits["generated"] - sum(
            t["completion_tokens"] for t in self.turns
        )
        require(remaining == available and remaining > 0, "generation budget")
        self._seed = seed
        info = {"error": None}
        self.diagnostics.append(info)
        start = perf_counter_ns()
        turn = None
        try:
            model, port = _ENDPOINTS[self._profile]
            cfg = PROFILES[model.lower()]
            args = {"model": model, "messages": messages}
            tokenize = {**args, "add_generation_prompt": True}
            if "chat_template_kwargs" in cfg:
                tokenize["chat_template_kwargs"] = cfg["chat_template_kwargs"]
            estimate = t83_client._post(port, "/tokenize", tokenize)
            p = estimate.get("count")
            if (
                estimate.get("max_model_len") != limits["context"]
                or not bounded(p)
                or not p
            ):
                raise ClientError("invalid_tokenizer")
            info["tokenized_prompt"] = p
            limit = min(remaining, limits["per_turn"], limits["context"] - p)
            if limit <= 0:
                raise ClientError("context_limit")
            payload = {
                **args,
                **cfg,
                "seed": seed,
                "max_tokens": limit,
                **self.build_options(messages),
            }
            turn = {
                "request": _digest(payload),
                "reply": None,
                "generation_limit": limit,
                "prompt_tokens": None,
                "completion_tokens": None,
                "total_tokens": None,
            }
            self.turns.append(turn)
            data = t83_client._post(port, "/v1/chat/completions", payload)
            _receipt(data, turn, info)
            return _content(data, model)
        except ClientError as exc:
            info["error"] = str(exc)
            raise
        finally:
            info["elapsed_ns"] = perf_counter_ns() - start
            if turn is not None:
                turn["elapsed_ns"] = info["elapsed_ns"]
