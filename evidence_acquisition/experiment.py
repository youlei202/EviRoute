"""Replay the same cases under fixed and observation-dependent purchases."""

import csv
import io
import itertools
import json
from dataclasses import dataclass
from pathlib import Path


SHARDS = ("CA", "DE", "FR", "GB", "US")
SPLITS = {"discovery": (210000, 128), "holdout": (310000, 256)}
BUDGETS = (2, 3, 4, 5, 6, 7, 9, 10)
PRIMARY_BUDGET = 3
SUMMARY_COST = 1
SHARD_COST = 2


@dataclass(frozen=True)
class Case:
    seed: int
    root_shard: str
    payment_id: int
    monitor: dict[str, float]
    overpaid_by_shard: dict[str, int]
    proofs: dict[str, list[list[int]]]


class EvidenceReader:
    """Expose purchased observations and charge for the entire requested batch."""

    def __init__(self, case: Case, budget: int):
        self._case = case
        self.remaining = budget

    def _charge(self, amount: int):
        if amount > self.remaining:
            raise ValueError("The purchase exceeds the remaining budget")
        self.remaining -= amount

    def read_summary(self, detailed: bool = False):
        self._charge(SUMMARY_COST)
        observations = self._case.overpaid_by_shard if detailed else self._case.monitor
        return observations.copy()

    def inspect_shards(self, shards: tuple[str, ...]):
        if len(set(shards)) != len(shards) or set(shards) - set(SHARDS):
            raise ValueError("Each requested shard must be known and distinct")
        self._charge(len(shards) * SHARD_COST)
        return tuple((shard, payment_id) for shard in shards
                     for payment_id, count in self._case.proofs[shard] if count > 1)


def load_bank(directory: Path, split: str):
    first, count = SPLITS[split]
    with (directory / f"{split}.jsonl").open(encoding="utf-8") as source:
        cases = tuple(Case(**json.loads(line)) for line in source)
    if tuple(case.seed for case in cases) != tuple(range(first, first + count)):
        raise ValueError(f"Unexpected case seeds in the {split} split")
    for case in cases:
        if any(set(values) != set(SHARDS)
               for values in (case.monitor, case.overpaid_by_shard, case.proofs)):
            raise ValueError(f"Case {case.seed} lacks a complete partition record")
        duplicates = [(shard, payment_id, count) for shard, rows in case.proofs.items()
                      for payment_id, count in rows]
        if duplicates != [(case.root_shard, case.payment_id, 2)]:
            raise ValueError(f"Case {case.seed} has inconsistent source evidence")
    return cases


def conditional_targets(reader: EvidenceReader, *, detailed: bool = False,
                        starting_summary: dict[str, float] | None = None):
    if starting_summary is None and reader.remaining < SUMMARY_COST + SHARD_COST:
        return ()
    summary = reader.read_summary(detailed) if starting_summary is None else starting_summary
    count = reader.remaining // SHARD_COST
    return tuple(sorted(SHARDS, key=lambda shard: (-summary[shard], shard))[:count])


def fixed_trial(case: Case, budget: int, targets: tuple[str, ...], *, buy_summary: bool = False):
    reader = EvidenceReader(case, budget)
    if buy_summary:
        reader.read_summary()
    evidence = reader.inspect_shards(targets)
    return int(evidence == ((case.root_shard, case.payment_id),))


def conditional_trial(case: Case, budget: int, *, detailed: bool = False, upfront: bool = False):
    reader = EvidenceReader(case, budget)
    targets = conditional_targets(reader, detailed=detailed,
                                  starting_summary=case.monitor if upfront else None)
    evidence = reader.inspect_shards(targets)
    return int(evidence == ((case.root_shard, case.payment_id),)), targets, budget - reader.remaining


def best_fixed_plan(cases: tuple[Case, ...], budget: int):
    count = min(len(SHARDS), budget // SHARD_COST)
    # With one duplicated ID and no false candidates, adding an affordable
    # partition preserves every existing successful report.
    _, plan = max((sum(fixed_trial(case, budget, targets) for case in cases), targets)
                  for targets in itertools.combinations(SHARDS, count))
    return plan


def csv_text(rows: list[dict]):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def report(data_directory: Path):
    banks = {split: load_bank(data_directory, split) for split in SPLITS}
    discovery = banks["discovery"]
    sweep, primary_pairs = [], []
    for budget in BUDGETS:
        selected_on_discovery = best_fixed_plan(discovery, budget)
        for split, cases in banks.items():
            best_plan = best_fixed_plan(cases, budget)
            fixed = [fixed_trial(case, budget, best_plan) for case in cases]
            conditional = [conditional_trial(case, budget) for case in cases]
            conditional_score = sum(trial[0] for trial in conditional)
            eligible_score = max(sum(fixed), conditional_score)
            sweep.append({
                "split": split,
                "budget": budget,
                "cases": len(cases),
                "best_fixed_partitions": "+".join(best_plan),
                "best_fixed_successes": sum(fixed),
                "discovery_selected_fixed_partitions": "+".join(selected_on_discovery),
                "discovery_selected_fixed_successes": sum(
                    fixed_trial(case, budget, selected_on_discovery) for case in cases),
                "summary_then_verify_successes": conditional_score,
                "best_allowing_adaptivity_successes": eligible_score,
                "gain_percentage_points": f"{100 * (eligible_score - sum(fixed)) / len(cases):.6f}",
                "adaptive_wins": sum(trial[0] > f for trial, f in zip(conditional, fixed, strict=True)),
                "fixed_wins": sum(f > trial[0] for trial, f in zip(conditional, fixed, strict=True)),
                "upfront_summary_successes": sum(conditional_trial(case, budget, upfront=True)[0]
                                                 for case in cases),
                "detailed_summary_successes": sum(conditional_trial(case, budget, detailed=True)[0]
                                                  for case in cases),
            })
            if split == "holdout" and budget == PRIMARY_BUDGET:
                for case, (hit, targets, spent) in zip(cases, conditional, strict=True):
                    primary_pairs.append({
                        "case_seed": case.seed,
                        "fixed_partitions": "+".join(best_plan),
                        "fixed_spend": SUMMARY_COST + len(best_plan) * SHARD_COST,
                        "fixed_success": fixed_trial(case, budget, best_plan, buy_summary=True),
                        "adaptive_partitions": "+".join(targets),
                        "adaptive_spend": spent,
                        "adaptive_success": hit,
                    })
    return {"budget_sweep.csv": csv_text(sweep), "primary_pairs.csv": csv_text(primary_pairs)}
