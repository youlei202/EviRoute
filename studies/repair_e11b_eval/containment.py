"""Evaluator only. Does one common, order-preserving list of columns suffice?
Rows are compared as bags of typed cells. No row filtering or duplicate removal.
"""
from collections import Counter


def _cell(value):
    return type(value).__name__, repr(value)


def contains(rows, gold):
    """Match SQLite fetch results. None means unavailable, [] is a valid empty result.

    For compatibility with E11 two zero-row results match regardless of width.
    Empty references are excluded from the missing-answer and recovery measures.
    """
    if rows is None or gold is None or len(rows) != len(gold):
        return False
    if not gold:
        return True
    width, need = len(rows[0]), len(gold[0])
    if width < need:
        return False
    if width == need:
        return Counter(tuple(map(_cell, r)) for r in rows) == Counter(
            tuple(map(_cell, r)) for r in gold)
    # Reject incompatible prefixes as early as possible. A match for column
    # marginals alone need not preserve row associations. Identical vectors
    # can use the earliest position since later positions leave fewer choices.
    expected = [tuple(map(_cell, r)) for r in gold]
    prefixes = {}
    def search(first, j, acc):
        if j == need:
            return True
        if j not in prefixes:
            prefixes[j] = Counter(r[:j + 1] for r in expected)
        seen = set()
        for col in range(first, width - (need - j) + 1):
            values = tuple(_cell(r[col]) for r in rows)
            if values in seen:
                continue
            seen.add(values)
            extended = [a + (v,) for a, v in zip(acc, values, strict=True)]
            if Counter(extended) == prefixes[j] and search(col + 1, j + 1, extended):
                return True
        return False
    return search(0, 0, [()] * len(rows))
