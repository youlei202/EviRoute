"""Offline numerical coverage for public development traces.

One citation addresses a whole successful tool reply. Complete, consistent
subsets may be combined across calls. A failed or contradictory reply can be
superseded by later replies, but cannot be cited as evidence. Numerical matches
alone (including constant SQL guesses) never prove query semantics or provenance.
Run after collection and inspect the cited queries separately for those claims.
"""

from decimal import Decimal

from t6_freeze_values import decode_value


def _target(truth):
    counts = {}
    for label, value in truth["receipt"].items():
        i = 0 if label == "current" else int(label.split(":", 1)[0])
        pair = value["after"]
        if (
            i in counts
            or len(pair) != 2
            or any(type(x) is not int or x < 0 for x in pair)
        ):
            raise ValueError("invalid reference counts")
        counts[i] = tuple(pair)
    if "current" not in truth["receipt"] or set(counts) != set(range(len(counts))):
        raise ValueError("incomplete reference versions")
    valid = {i for i, pair in counts.items() if i and pair == (0, 0)}
    decision = "keep" if counts[0] == (0, 0) else ("change" if valid else "none")
    return counts, valid, decision


def _integer(x):
    # Accept exactly integral numeric results, including DuckDB's typed DECIMAL.
    if type(x) is dict:
        x = decode_value(x)
    if type(x) not in (int, float, Decimal) or x < 0 or x != int(x):
        raise ValueError("expected a nonnegative integer")
    return int(x)


def _covered(reply, counts):
    if (
        not isinstance(reply, dict)
        or reply.get("ok") is not True
        or reply.get("truncated") is not False
    ):
        return set()
    rows = reply.get("rows")
    if not isinstance(rows, (list, tuple)):
        return set()
    seen = set()
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            return set()
        try:
            i, missing, extra = map(_integer, row)
        except (ArithmeticError, ValueError):
            return set()
        if i in seen or counts.get(i) != (missing, extra):
            return set()
        seen.add(i)
    return seen


def _identifiers(items):
    return (
        isinstance(items, list)
        and all(type(i) is int and i > 0 for i in items)
        and len(items) == len(set(items))
    )


def score(trace, truth):
    """Calculate first, cumulative F and cited Y independently of arm and timing."""
    counts, valid, decision = _target(truth)
    steps = trace["steps"]
    evidence = {}
    seen = set()
    first_at = None
    answer = {}
    for index, step in enumerate(steps):
        action = step.get("action")
        if isinstance(action, dict) and "submit" in action:
            if index == len(steps) - 1 and isinstance(action["submit"], dict):
                answer = action["submit"]
            break
        if step.get("id") is None:
            continue
        ident = step["id"]
        if type(ident) is not int or ident != len(evidence) + 1:
            raise ValueError("tool IDs must be contiguous and one-based")
        evidence[ident] = set()
        if isinstance(action, dict) and set(action) in ({"sql"}, {"explore"}):
            evidence[ident] = _covered(step.get("reply"), counts)
        seen.update(evidence[ident])
        if first_at is None and seen == counts.keys():
            first_at = ident

    citations = answer.get("citations")
    choices = answer.get("valid")
    decision_ok = answer.get("decision") == decision
    valid_ok = _identifiers(choices) and set(choices) == valid
    citations_ok = (
        _identifiers(citations)
        and all(evidence.get(i) for i in citations)
        and set().union(*(evidence[i] for i in citations)) == counts.keys()
    )
    return {
        "first": first_at == 1,
        "first_at": first_at,
        "F": first_at is not None,
        "submitted": bool(answer),
        "decision_ok": decision_ok,
        "valid_ok": valid_ok,
        "citations_ok": citations_ok,
        "Y": decision_ok and valid_ok and citations_ok,
    }
