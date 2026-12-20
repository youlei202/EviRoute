"""Second development protocol. Keep the original T8.3 experiment immutable."""

import argparse
import json
from hashlib import sha256
from itertools import product
from pathlib import Path
from time import perf_counter_ns

import t83_client
from pairing_preflight import ARMS
from sqlglot.errors import SqlglotError
from step4_readonly import encode
from step4_tool_smoke import PROFILES
from t6_freeze_access import bounded, limits, require
from t83 import Trial
from t83_audit import CACHE, PROFILES_83, TASKS, Recorded, replay
from t83_client import _ENDPOINTS, ClientError, Live, _content, _digest, _receipt
from t83_dev import checkpoints, counters, trial, verify_trace
from t83_sites import FINAL, sites

VERSION = "single-v2"
TEXT = {"type": "string"}
INTEGER = {"type": "integer"}


def obj(**fields):
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def schema(arm, indexed, final):
    require(arm in ARMS, "unknown arm")
    submit = obj(submit=obj(answer=TEXT, evidence={"type": "array", "items": INTEGER}))
    if final:
        return submit
    choices = []
    if indexed:
        choices.append(
            obj(
                source={"type": "array", "items": INTEGER, "minItems": 2, "maxItems": 2}
            )
        )
    if arm in ("A", "B"):
        choices.append(obj(sql=TEXT))
    else:
        for goal, proposal in [
            (["release", "audit"], TEXT),
            (["explore"], {"type": "null"}),
        ]:
            choices.append(
                obj(
                    check=obj(
                        report=TEXT,
                        roster=TEXT,
                        proposal=proposal,
                        goal={"type": "string", "enum": goal},
                    )
                )
            )
    return {"anyOf": [*choices, submit]}


def options(arm, indexed, messages):
    final = messages[-1]["content"].endswith(FINAL)
    return {"structured_outputs": {"json": schema(arm, indexed, final)}}


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate field")
    return dict(pairs)


class Single:
    """Delegate observations and accounting to Trial, with a provenance overlay."""

    run = Trial.run

    def __init__(self, base):
        self.base = base
        require(
            not base.trace and len(base.messages) == 2, "fresh investigation required"
        )
        if not base.indexed:
            system = base.messages[0]["content"]
            start = system.index("If files are included")
            end = system.index("Submit with")
            base.messages[0]["content"] = (
                system[:start]
                + "All SQL files are included. Use them directly. No source action is available.\n"
                + system[end:]
            )

    def __getattr__(self, key):
        return getattr(self.base, key)

    def options(self, messages):
        return options(self.arm, self.indexed, messages)

    def action(self, cmd):
        # Reject even duplicate JSON keys that the original json.loads would merge.
        require(
            json.loads(self.messages[-1]["content"], object_pairs_hook=unique) == cmd,
            "action drift",
        )
        if isinstance(cmd, dict) and "source" in cmd:
            args = cmd["source"]
            require(
                type(args) is list
                and len(args) == 2
                and all(type(v) is int for v in args),
                "source pair required",
            )
        result = self.base.action(cmd)
        if "check" not in cmd or not result["ok"] or cmd["check"]["goal"] != "explore":
            return result
        start = perf_counter_ns()
        try:
            bound = sites(
                self._paid(), self.public["catalog"], cmd["check"], result["value"]
            )
            enriched = {**result, "sites": bound}
            if self.count(encode(enriched)) <= limits["reply_tokens"]:
                return enriched
        except (
            ValueError,
            KeyError,
            IndexError,
            SqlglotError,
            RecursionError,
            OverflowError,
        ):
            pass
        finally:
            self.metadata.append(perf_counter_ns() - start)
        return result


class Constrained(Live):
    """One HTTP request with a grammar, under the original limits and receipt checks."""

    def __init__(self, profile, build_options):
        super().__init__(profile)
        self.build_options = build_options

    def complete(self, messages, remaining, seed):
        require(
            seed == 11 and len(self.diagnostics) < limits["model_calls"],
            "protocol budget",
        )
        require(
            not self.diagnostics or not self.diagnostics[-1]["error"], "terminal error"
        )
        available = limits["generated"] - sum(
            t["completion_tokens"] for t in self.turns
        )
        require(remaining == available and remaining > 0, "generation budget")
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


def rerun(base, row):
    require(row["protocol"] == VERSION, "wrong version")
    study = Single(base)
    return study.run(Recorded(row, study.options), 11)


def check(row, profile, name, arm, counts):
    result = replay(row, profile, name, arm, counts, repeat=rerun)
    checks = [
        a["response"]
        for m, a in zip(row["messages"][2::2], row["observations"], strict=False)
        if json.loads(m["content"]).get("check", {}).get("goal") == "explore"
        and a["response"]["ok"]
    ]
    return {
        **result,
        "explored": len(checks),
        "located": sum("sites" in r for r in checks),
    }


def save(path, data):
    with path.open("x") as f:
        f.write(encode(data) + "\n")


def investigate(profile, counts, out, arms):
    out.mkdir(exist_ok=True, parents=True)
    for name, arm in product(TASKS, arms):
        path = out / f"{name}-{arm}.json"
        require(not path.exists(), "no overwrites")
        with trial(arm, counts, **TASKS[name]) as base:
            study = Single(base)
            row = study.run(Constrained(profile, study.options), 11)
        row.update(
            profile=profile,
            arm=arm,
            seed=11,
            kind="development",
            protocol=VERSION,
            checkpoints=checkpoints(row),
        )
        save(path, row)
        verify_trace(row)
        print(profile, name, arm, row["stop"], flush=True)
        require(row["stop"] != "service_failure", "service failure, later slots unrun")


def smoke(profile, path):
    # Transport probe only. No development case or oracle fields.
    data = []
    for arm, indexed, final in [
        ("A", True, False),
        ("D", False, False),
        ("B", False, True),
    ]:
        msgs = [
            {
                "role": "user",
                "content": 'Return exactly {"submit":{"answer":"ok","evidence":[]}}.'
                + (FINAL if final else ""),
            }
        ]
        client = Constrained(profile, lambda m, a=arm, b=indexed: options(a, b, m))
        try:
            raw = client.complete(msgs, limits["generated"], 11)
            require(
                json.loads(raw, object_pairs_hook=unique)
                == {"submit": {"answer": "ok", "evidence": []}},
                "unexpected smoke answer",
            )
        finally:
            data.append(
                {
                    "arm": arm,
                    "indexed": indexed,
                    "final": final,
                    "turns": client.turns,
                    "diagnostics": client.diagnostics,
                }
            )
            save(path / f"smoke-{profile}-{arm}.json", data[-1])
    print("transport ok", profile)


def audit(root, counts):
    records = {}
    for profile, name, arm in product(PROFILES_83, TASKS, ARMS):
        slot = f"{profile}/{name}-{arm}"
        body = (root / (slot + ".json")).read_bytes()
        try:
            records[slot] = {
                **check(json.loads(body), profile, name, arm, counts),
                "sha256": sha256(body).hexdigest(),
            }
        except Exception as exc:
            raise ValueError(f"{slot}: {exc}") from exc
    require(
        set(records)
        == {str(f.relative_to(root).with_suffix("")) for f in root.glob("*/*.json")},
        "unregistered trial",
    )
    return {"protocol": VERSION, "trials": records}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=("audit", "smoke", "live"))
    p.add_argument("root", type=Path)
    p.add_argument("--profile", choices=PROFILES_83)
    p.add_argument("--arms", choices=("AB", "CD", "ABCD"), default="ABCD")
    p.add_argument("--tokenizers", type=Path, default=CACHE)
    args = p.parse_args()
    if args.mode == "audit":
        print(json.dumps(audit(args.root, counters(args.tokenizers)), indent=2))
    elif not args.profile:
        p.error("profile required")
    elif args.mode == "smoke":
        smoke(args.profile, args.root)
    else:
        investigate(
            args.profile, counters(args.tokenizers), args.root / args.profile, args.arms
        )
