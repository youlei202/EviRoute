"""Read-only adaptations for a separate follow-up. No inference endpoint or scorer.

The host owns the isolated DuckDB connection, the callback, and the count
function from t893c.setup(). Internal expert calls never acquire evidence IDs.
See external_agent_design.md for sources and differences from the originals.
"""

import json
from time import perf_counter_ns

import t893d_method as core
from step4_readonly import encode
from t6_freeze_access import limits, require
from t83_single import INTEGER, TEXT, obj, unique

ARMS = ("spider_lite", "thucy")
PROMPTS = {
    "spider_lite": """You are the database analyst in a local DuckDB workspace.
The task packet supplies the schema and report in place of project files.
Survey the available tables and columns before choosing your action. Use
{"local_sql":{"purpose":"brief objective","sql":"..."}} to explore or check
your result. Each response is a direct observation, not a saved file.
Use your earlier actions and observations to correct errors and resolve gaps.
An empty result may need investigation. Check that the result answers the
task before terminating with submit. Repeating an identical SQL action
triggers a warning on the second attempt and stops the run on the third.""",
    "verifier": """Lead an evidence-based verification. Survey the supplied sources
and assign scoped questions to specialists. Each assignment is a fresh session.
Use {"survey":"request"} for a high-level inventory or {"schema":"question"}
for structural details if needed. For actual data delegate with
{"ask_sql":{"question":"...","schema_info":"relevant schema context"}}.
You may ask follow-up questions. Each SQL handoff includes the expert's choice
of sources and the raw SQL activity for that assignment. Check each finding
against the actual returns. Specialist reports alone are not evidence. You alone
choose the disposition, passing set and citations. Cite the observed SQL IDs.
All roles share nine model calls including delegations, replies and submission.
A new SQL assignment needs at least four calls including final submission.
The supplied schema is already available. Reserve enough calls to acquire data.""",
    "survey": """Give a short inventory of available data sources and their scope
from the supplied metadata. Do not infer unseen data. Return {"report":"..."}.""",
    "schema": """Answer a structural question using the supplied schema, declared
keys and report. Name relevant columns and relationships. Do not infer data
values or undeclared constraints. Return {"report":"..."}.""",
    "sql": """Answer the verifier's assigned question using DuckDB. Only you can
run queries. Use {"sql":"..."} for one read-only statement. Correct errors
using actual observations. Use focused queries and combine results where useful.
Return {"finding":{"answer":"...","sources":[...]}} to the verifier. Link each
factual claim to the IDs of relevant successful queries from this assignment.
The verifier can inspect the raw record of your calls. Exclude exploratory
and failed calls. Describe gaps if the evidence falls short. Do not submit.""",
}
SUBMIT = core.schema("B", "last")
ACTIONS = {
    "local_sql": obj(local_sql=obj(purpose=TEXT, sql=TEXT)),
    "survey": obj(survey=TEXT),
    "schema": obj(schema=TEXT),
    "ask_sql": obj(ask_sql=obj(question=TEXT, schema_info=TEXT)),
    "sql": core.schema("B", "first"),
    "finding": obj(finding=obj(answer=TEXT, sources={"type": "array", "items": INTEGER})),
    "report": obj(report=TEXT),
    "submit": SUBMIT,
}


def prompt(role):
    parts = [core.TASK, PROMPTS[role]]
    if role in ("spider_lite", "sql"):
        parts.append(
            core.base.SQL.replace('{"sql":"..."}', "the local_sql action")
            if role == "spider_lite"
            else core.base.SQL
        )
    parts.append(
        "Use only the actions listed for this turn. Only the lead or solo analyst may submit."
    )
    return "\n".join(parts)


def options(role, turns, reads, observed, assigned):
    """Reserve handoff and submission turns. The model chooses every query."""
    if role == "spider_lite":
        return (["local_sql"] if turns >= 2 and reads else []) + (["submit"] if observed else [])
    if role == "verifier":
        choices = ["submit"] if observed else []
        if turns >= 4 and reads:
            choices.append("ask_sql")
        # An optional metadata consultation costs two calls.
        if turns >= (3 if observed else 6):
            choices.extend(("survey", "schema"))
        return choices
    if role == "sql":
        return (["sql"] if turns >= 3 and reads else []) + (["finding"] if assigned else [])
    return ["report"] if turns >= 2 else []


def _matches(value, spec):
    kind = spec["type"]
    if kind == "object":
        fields = spec["properties"]
        return (
            type(value) is dict
            and value.keys() == fields.keys()
            and all(_matches(value[k], v) for k, v in fields.items())
        )
    if kind == "array":
        return type(value) is list and all(_matches(v, spec["items"]) for v in value)
    if kind == "integer":
        return type(value) is int
    return kind == "string" and type(value) is str and ("enum" not in spec or value in spec["enum"])


def parse(content, choices):
    try:
        action = json.loads(content, object_pairs_hook=unique)
    except (TypeError, ValueError, RecursionError):
        return None
    if any(_matches(action, ACTIONS[key]) for key in choices):
        return action
    return None


def _ask(call, slot, model, seed, messages, remaining, choices):
    specs = [ACTIONS[key] for key in choices]
    schema = specs[0] if len(specs) == 1 else {"anyOf": specs}
    maximum = min(remaining, limits["per_turn"])
    body = {
        **core.PROFILES[model.lower()],
        "model": model,
        "seed": seed,
        "messages": list(messages),
        "max_tokens": maximum,
        "structured_outputs": {"json": schema},
    }
    packet = {"slot": slot, "body": body}
    address = core.base.digest(packet)
    result = call(packet)
    require(result["address"] == address, "wrong response address")
    usage = result["usage"]
    p, n, total = (usage[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
    ctx, cap = result["count"], result["limit"]
    require(
        all(type(i) is int for i in (p, n, total, ctx, cap))
        and 0 < ctx < limits["context"]
        and cap == min(maximum, limits["context"] - ctx)
        and p > 0
        and p + cap <= limits["context"]
        and 0 <= n <= cap
        and total == p + n,
        "invalid model accounting",
    )
    content = result["content"] if result["finish"] == "stop" else None
    return result, parse(content, choices), n


def _messages(role, info, assignment=None):
    messages = [
        {"role": "system", "content": prompt(role)},
        {"role": "user", "content": encode(info)},
    ]
    if assignment:
        messages[1]["content"] += "\nAssignment\n" + encode(assignment)
    return messages


def _handoff(action, observations):
    """Keep claims distinct from the unedited SQL log visible to the submitting agent."""
    if "report" in action:
        return action
    return {**action, "sql_activity": list(observations.values())}


def investigate(db, request, *, arm, model, seed, slot, call, count):
    """One independent investigation using the frozen SQL tool and receipt format."""
    require(
        arm in ARMS
        and model in core.MODELS
        and type(seed) is int
        and seed in core.SEEDS
        and type(slot) is str
        and slot.strip(),
        "protocol",
    )
    start = perf_counter_ns()
    info = core.visible(db, request)
    setup_ns = perf_counter_ns() - start
    guard = {**info, "tables": {name.lower() for name in info["tables"]}}
    role = "spider_lite" if arm == "spider_lite" else "verifier"
    lead = messages = _messages(role, info)
    steps, forwarded, observations = [], set(), {}
    recommended = set()
    remaining, reads = limits["generated"], limits["tools"]
    ident = repeats = invalid = 0
    previous = None
    reason = "turn_limit"
    for i in range(limits["model_calls"]):
        turns = limits["model_calls"] - i
        if not remaining:
            reason = "token_limit"
            break
        choices = options(role, turns, reads, ident, observations)
        if not choices:
            reason = "insufficient_turns"
            break
        state = {
            "role": role,
            "turns_left": turns,
            "reads_left": reads,
            "allowed_actions": choices,
        }
        context = messages[:-1] + [
            {"role": "user", "content": messages[-1]["content"] + "\n" + encode(state)}
        ]
        key = f"external-v1-{slot}-{arm}-{model}-{seed}-{i}"
        result, action, used = _ask(call, key, model, seed, context, remaining, choices)
        remaining -= used
        step = {"role": role, "model": result, "action": action}
        steps.append(step)
        messages.append({"role": "assistant", "content": encode(action or {})})
        if not action:
            invalid += 1
            if role == "spider_lite" and invalid > 3:
                reason = "parse_limit"
                break
            note = {"error": "Invalid or truncated action. Use one allowed JSON action."}
        elif "submit" in action:
            reason = "submitted"
            break
        elif role == "verifier":
            role = "sql" if "ask_sql" in action else next(iter(action))
            observations = {}
            messages = _messages(role, info, action)
            continue
        elif "finding" in action or "report" in action:
            note = _handoff(action, observations)
            forwarded.update(observations)
            if "finding" in action:
                recommended.update(observations.keys() & set(action["finding"]["sources"]))
            messages, role = lead, "verifier"
        else:
            if role == "spider_lite":
                step["purpose"] = action["local_sql"]["purpose"]
                action = step["action"] = {"sql": action["local_sql"]["sql"]}
                repeats = repeats + 1 if previous == action else 1
                previous = action
            if repeats >= 2:
                # Lite suppresses the duplicate before the environment step.
                reads -= 1
                step.update(paid=1, blocked="repeat")
                if repeats == 3:
                    reason = "repeated_action"
                    break
                note = {"error": "Repeated action blocked. Choose a different action."}
            else:
                ident += 1
                step.update(id=ident, **core.base.execute(db, request, guard, "B", action, count))
                require(step["paid"] == 1 and not step["host"], "unexpected SQL meter")
                reads -= step["paid"]
                note = {"id": ident, "result": step["reply"]}
                if role == "sql":
                    observations[ident] = {**action, **note}
                else:
                    forwarded.add(ident)
        messages.append({"role": "user", "content": encode(note)})
    citations = (steps[-1]["action"] or {}).get("submit", {}).get("citations", [])
    return {
        "slot": slot,
        "arm": arm,
        "model": model,
        "seed": seed,
        "input_sha256": core.base.digest(info),
        "setup_ns": setup_ns,
        "setup_reads": 1,
        "paid": limits["tools"] - reads,
        "generated": limits["generated"] - remaining,
        "steps": steps,
        "stop": reason,
        "forwarded": sorted(forwarded),
        "recommended": sorted(recommended),
        "unforwarded_citations": sorted(set(citations) - forwarded),
    }
