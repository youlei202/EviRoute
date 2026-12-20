"""Deterministic decision for a single, fixed audit request on one snapshot.

Only consume declared, complete evidence and the visible report's number of
switches. This rule cannot authenticate the semantics of an arbitrary SELECT.
The caller must establish those semantics before acting on an audit in practice.
In a replay, its proposed decision and evidence are independently evaluated.
"""

from t6_freeze_values import decode_value


def _number(value):
    n = decode_value(value)
    if type(n) is not int or n < 0:
        raise ValueError("invalid count")
    return n


def decide(k, observations):
    """Return the earliest complete answer. All counts must agree within its prefix."""
    if type(k) is not int or k < 1:
        raise ValueError("expected a positive number of independent switches")
    facts = {}
    references = []
    for i, reply in enumerate(observations, 1):
        if (
            reply.get("ok") is not True
            or reply.get("truncated") is not False
            or reply.get("columns") != ["variant", "missing", "extra"]
        ):
            continue
        part = {}
        try:
            for row in reply["rows"]:
                v, m, e = map(_number, row)
                if v > k or v in part:
                    raise ValueError("unexpected or repeated version")
                part[v] = (m, e)
        except (ArithmeticError, TypeError, KeyError, ValueError):
            continue
        if any(v in facts and facts[v] != pair for v, pair in part.items()):
            break
        if set(part) - facts.keys():
            references.append(i)
        facts.update(part)
        if len(facts) == k + 1:
            valid = [j for j in range(1, k + 1) if facts[j] == (0, 0)]
            return {
                "decision": "keep"
                if facts[0] == (0, 0)
                else ("change" if valid else "none"),
                "valid": valid,
                "citations": references,
            }
    return {"decision": "unknown", "valid": [], "citations": []}
