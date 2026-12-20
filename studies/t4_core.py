"""Exact decisions on a finite, independently covered history domain.

The caller must derive *complete* admissible answers per history, not provide
a list of conjectures. A genuine 'no remedy' is itself a proved answer.
A test is an available observation with a deterministic prediction per world.
"""

from collections import defaultdict
from functools import cache


def _name(s):
    return isinstance(s, str) and bool(s.strip())


def _minimal(items, fails):
    """An inclusion-minimal obstruction for a monotone failure predicate."""
    left = list(items)
    for x in items:
        rest = [i for i in left if i != x]
        if fails(rest):
            left = rest
    return left


class _Domain:
    def __init__(self, allowed, tests, observed, costs):
        if tests is None:
            tests = {}
        if observed is None:
            observed = {}
        if costs is None and isinstance(tests, dict):
            costs = dict.fromkeys(tests, 1)
        if not all(isinstance(d, dict) for d in (allowed, tests, observed, costs)):
            raise ValueError("expected named worlds, facts, replies and costs")
        for w, choices in allowed.items():
            if (
                not _name(w)
                or not isinstance(choices, (set, frozenset))
                or not choices
                or not all(map(_name, choices))
            ):
                raise ValueError("each history needs at least one complete answer")
        for q, pred in tests.items():
            if (
                not _name(q)
                or not isinstance(pred, dict)
                or pred.keys() != allowed.keys()
                or not all(map(_name, pred.values()))
            ):
                raise ValueError("each query needs a prediction in every history")
        if costs.keys() != tests.keys() or any(
            type(n) is not int or n < 1 for n in costs.values()
        ):
            raise ValueError("expected a positive integer cost per fact")
        if not observed.keys() <= tests.keys() or not all(
            map(_name, observed.values())
        ):
            raise ValueError("unknown fact or unusable observation")
        self.worlds = tuple(sorted(allowed))
        self.choices = {w: frozenset(s) for w, s in allowed.items()}
        self.tests, self.observed, self.costs = tests, observed, costs
        self.queries = tuple(sorted(tests.keys() - observed.keys()))
        self.active = self.match(observed)

    def match(self, facts):
        return tuple(
            w
            for w in self.worlds
            if all(self.tests[q][w] == self.observed[q] for q in facts)
        )

    def common(self, worlds):
        if not worlds:
            return frozenset()
        return frozenset.intersection(*(self.choices[w] for w in worlds))

    def obstruction(self, worlds):
        return _minimal(worlds, lambda subset: bool(subset) and not self.common(subset))

    def parts(self, worlds, queries):
        buckets = defaultdict(list)
        for w in worlds:
            buckets[tuple(self.tests[q][w] for q in queries)].append(w)
        return {k: tuple(v) for k, v in sorted(buckets.items())}


def solve(allowed, tests=None, *, observed=None, costs=None, budget=None):
    """Minimax remaining cost to closure or certified inability to close.

    A nonnegative budget limits immediate dispatch. 'worst' always refers to
    the unrestricted optimum. If this step is affordable, inspect the actual
    reply and call again with the remaining budget.
    """
    if budget is not None and (type(budget) is not int or budget < 0):
        raise ValueError("nonnegative remaining budget required")
    d = _Domain(allowed, tests, observed, costs)
    active = d.active
    result = {
        "worlds": list(active),
        "common": sorted(d.common(active)),
        "obstruction": [],
        "query": None,
        "worst": 0,
    }
    if not active:
        core = _minimal(sorted(d.observed), lambda facts: not d.match(facts))
        return result | {"status": "conflict", "conflict": core}
    if result["common"]:
        return result | {"status": "closed"}

    # All possible queries together partition the site into observable cells.
    # A hopeless cell must not prevent reaching an answer in other cells.
    cells = d.parts(active, d.queries).values()
    live = frozenset(w for cell in cells if d.common(cell) for w in cell)
    if not live:
        cores = [d.obstruction(cell) for cell in cells]
        return result | {
            "status": "blocked",
            "obstruction": cores[0],
            "blocked_by": cores,
        }

    @cache
    def optimum(worlds):
        if live.isdisjoint(worlds) or d.common(worlds):
            return 0, None
        # A prior test is constant on every descendant of its reply and
        # can never be chosen again. No explicit tested-set state is needed.
        options = []
        for q in d.queries:
            groups = d.parts(worlds, (q,))
            if len(groups) > 1:
                options.append(
                    (d.costs[q] + max(optimum(g)[0] for g in groups.values()), q)
                )
        return min(options)

    cost, q = optimum(active)
    result.update(worst=cost, obstruction=d.obstruction(active))
    if budget is not None and d.costs[q] > budget:
        return result | {"status": "budget", "planned": q, "required": d.costs[q]}
    branches = {}
    for (value,), rows in d.parts(active, (q,)).items():
        branches[value] = {
            "common": sorted(d.common(rows)),
            "worlds": list(rows),
            "worst": optimum(rows)[0],
            "blocked": live.isdisjoint(rows),
        }
    return result | {"status": "probe", "query": q, "branches": branches}


def fixed(allowed, tests=None, *, observed=None, costs=None):
    """Minimum-cost one-shot set guaranteed to close on every possible reply.

    Instead of enumerating obstructions, separate the first offending cell.
    Every sufficient extension must split its obstruction. A permanently
    indistinguishable obstruction rules out all extensions.
    """
    d = _Domain(allowed, tests, observed, costs)
    if not d.active:
        raise ValueError("cannot plan on contradictory evidence")
    best, tried = None, set()

    def visit(chosen, cost):
        nonlocal best
        if chosen in tried or (best and cost > best[0]):
            return
        tried.add(chosen)
        for rows in d.parts(d.active, sorted(chosen)).values():
            if not d.common(rows):
                core = d.obstruction(rows)
                for q in d.queries:
                    if q not in chosen and len(d.parts(core, (q,))) > 1:
                        visit(chosen | {q}, cost + d.costs[q])
                return
        candidate = (cost, len(chosen), sorted(chosen))
        if best is None or candidate < best:
            best = candidate

    visit(frozenset(), 0)
    if best is None:
        return {"cost": None, "queries": None}
    return {"cost": best[0], "queries": best[2]}
