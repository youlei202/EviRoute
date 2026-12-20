"""Reproduce the descriptive EviRoute replay. Run with Python 3.10+.

python3 -B routing_check.py /path/to/EviRoute

The zero-last rule and strata are post hoc diagnostics, not held-out policy
selection. Fixed-plan ceilings use the evaluated bank in hindsight. There are
no LLM or production traffic results here.
"""
import csv
import sys
from collections import Counter
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
sys.path.insert(0, str(root))
from evidence_acquisition.experiment import (
    EvidenceReader, SHARDS, SHARD_COST, SUMMARY_COST, best_fixed_plan,
    conditional_trial, fixed_trial, load_bank
)


def zero_last(case, cap):
    reader = EvidenceReader(case, cap)
    if cap < SHARD_COST + SUMMARY_COST:
        return 0
    observation = reader.read_summary()
    order = sorted(SHARDS, key=lambda x: (observation[x] == 0, -observation[x], x))
    result = reader.inspect_shards(tuple(order[:reader.remaining // SHARD_COST]))
    return int(result == ((case.root_shard, case.payment_id),))


def fixed(cases, budget, training):
    targets = best_fixed_plan(training, budget)
    return sum(fixed_trial(c, budget, targets) for c in cases)


def by_sign(cases):
    strata = Counter()
    hits = Counter()
    for c in cases:
        best = max(c.monitor.values())
        key = "positive" if best > 0 else "negative" if best < 0 else "zero"
        strata[key] += 1
        hits[key] += conditional_trial(c, 3)[0]
    return {s: [hits[s], n] for s, n in sorted(strata.items())}


if __name__ == "__main__":
    training = load_bank(root / "data", "discovery")
    test = load_bank(root / "data", "holdout")
    print("bank, n, exact-zero net at fault site, budget-3 hits and n by maximum net")
    for name, bank in [("discovery", training), ("holdout", test)]:
        print(name, len(bank), sum(c.monitor[c.root_shard] == 0 for c in bank), by_sign(bank))
    train_ids, test_ids = [{(c.root_shard, c.payment_id) for c in cases} for cases in (training, test)]
    print("unique test (site, ID) pairs, also in discovery", len(test_ids), len(test_ids & train_ids))
    out = csv.writer(sys.stdout, lineterminator=chr(10))
    out.writerow(["cap", "fixed_discovery", "fixed_hindsight", "fixed_hindsight_after_fee",
                  "original", "posthoc_zero_last", "new_hits", "lost_hits",
                  "expected_original_hits_uniform_permutation"])
    roots = Counter(c.root_shard for c in test)
    for cap in range(2, 12):
        hits = changes = gains = losses = 0
        scopes = Counter()
        for case in test:
            hit, locations, _ = conditional_trial(case, cap)
            changed = zero_last(case, cap)
            scopes.update(locations)
            hits += hit
            changes += changed
            gains += int(hit < changed)
            losses += int(hit > changed)
        # All cases have the same intake. Under a uniform permutation, every
        # target is paired with each of the 256 scopes with probability 1/256.
        perm_mean = sum(roots[x] * scopes[x] for x in SHARDS) / len(test)
        out.writerow([cap, fixed(test, cap, training), fixed(test, cap, test),
                      fixed(test, cap - SUMMARY_COST, test), hits, changes,
                      gains, losses, perm_mean])
