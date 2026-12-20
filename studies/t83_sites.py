"""Post-hoc, one-turn readout check. No edits to the T8.3 live protocol."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

import sqlglot as sg
import t81
from step4_readonly import encode
from t6_freeze_access import limits, require
from t81_fixtures import cases
from t83_client import ClientError, Live
from t83_dev import counters, trial

FINAL = "\nSubmit now. This is the last turn."


def sites(files, schema, check, value):
    """Derive locations from the same restricted SQL accepted by the binder."""
    name = check["report"]
    views = {k.rsplit("/", 1)[-1].lower(): k for k in files if k != name}
    require(len(views) == len(files) - 1, "duplicate stem")
    report = t81.compile_report(
        files[name], schema, check["roster"], {k: files[v] for k, v in views.items()}
    )
    require(set(value) == set(report.candidates), "unexpected alternatives")
    locations = []

    def walk(path):
        q = sg.parse_one(files[path], read="duckdb")
        parent = q.args["from_"].this.name.lower()
        if parent in views:
            walk(views[parent])

        def add(op, node):
            require(report.factors[len(locations)].op == op, "operator mismatch")
            locations.append(
                {"file": path + ".sql", "clause": node.sql(dialect="duckdb")}
            )

        # Only the left spine can contain further factors. EXISTS precedes
        # local filters within a SELECT, even when WHERE text interleaves them.
        for j in q.args.get("joins", []):
            add("L" if j.side == "LEFT" else "E" if j.kind == "SEMI" else "I", j)
        if q.args.get("where"):
            terms = list(t81._parts(q.args["where"].this))
            for item in terms:
                if isinstance(item, sg.exp.Exists):
                    add("E", item)
            for item in terms:
                if not isinstance(item, sg.exp.Exists):
                    add(item.key.upper(), item)

    walk(name)
    require(len(locations) == len(report.factors), "missing factors")
    return {
        str(i): site
        for i, site in enumerate(locations)
        if report.factors[i].op in t81.OPTIONS
    }


def fork(t, row):
    require(t.messages == row["messages"][:2], "wrong prompt")
    for i, obs in enumerate(row["observations"]):
        msg = row["messages"][2 + 2 * i]
        require(msg["role"] == "assistant", "wrong turn")
        cmd = json.loads(msg["content"])
        if "submit" in cmd:
            break
        reply = t.action(cmd)
        require(
            reply == obs["response"] and len(t.trace) == obs["after"],
            "changed observation",
        )
        if cmd.get("check", {}).get("goal") != "explore" or not reply["ok"]:
            continue
        prefix = row["messages"][: 4 + 2 * i]
        require(
            len(prefix) == 4 + 2 * i and prefix[-1]["role"] == "user",
            "missing tool message",
        )
        first, sep, rest = prefix[-1]["content"].partition("\n")
        require(first == encode(reply) and sep, "changed response")
        if not rest.endswith(FINAL):
            rest += FINAL
        located = {
            **reply,
            "sites": sites(
                t._paid(), t.public["catalog"], cmd["check"], reply["value"]
            ),
        }
        budget = limits["generated"] - sum(
            r["completion_tokens"] for r in row["turns"][: i + 1]
        )
        if (
            t.count(encode(located)) > limits["reply_tokens"]
            or i + 1 >= limits["model_calls"]
            or budget <= 0
        ):
            return None

        def last(r, prefix=prefix, sep=sep, rest=rest):
            return [*prefix[:-1], {"role": "user", "content": encode(r) + sep + rest}]

        return {
            "plain": last(reply),
            "located": last(located),
            "remaining": budget,
            "after": len(t.trace),
        }
    return None


def run(row, counts, branch, client):
    with trial(row["arm"], counts, case=cases()[4]) as t:
        pair = fork(t, row)
        if pair is None:
            return {"stop": "ineligible"}
        messages = pair[branch]
        result = {
            "prefix_sha256": sha256(encode(messages).encode()).hexdigest(),
            "after": pair["after"],
            "remaining": pair["remaining"],
            "last": messages[-1],
        }
        try:
            raw = client.complete(messages, pair["remaining"], row["seed"])
            result["raw"] = raw
            cmd = json.loads(raw)
            require(type(cmd) is dict and "submit" in cmd, "final action required")
            t.action(cmd)
            result.update(stop="submitted", submit=t.submit)
        except ClientError as exc:
            result["stop"] = str(exc)
        except (ValueError, RecursionError):
            result["stop"] = "invalid_action"
        return {**result, "turns": client.turns, "diagnostics": client.diagnostics}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--profile", choices=("q36", "oss"), required=True)
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--tokenizers", type=Path, required=True)
    p.add_argument("--live", action="store_true")
    args = p.parse_args()
    counts = counters(args.tokenizers)
    base = args.base
    profile = args.profile
    for arm in "CD":
        buf = (base / profile / f"views-{arm}.json").read_bytes()
        row = json.loads(buf)
        require(
            (row["profile"], row["arm"], row["seed"]) == (profile, arm, 11),
            "wrong slot",
        )
        for branch in ("plain", "located"):
            fn = base / f"post-{profile}-{arm}-{branch}.json"
            if not args.live:
                with trial(arm, counts, case=cases()[4]) as t:
                    pair = fork(t, row)
                print(fn, "eligible" if pair else "ineligible")
                continue
            require(not fn.exists(), "already attempted")
            out = run(row, counts, branch, Live(profile))
            with fn.open("x") as f:
                json.dump(
                    {**out, "branch": branch, "source": sha256(buf).hexdigest()},
                    f,
                    indent=2,
                    ensure_ascii=False,
                )
            print(fn, out["stop"])


if __name__ == "__main__":
    main()
