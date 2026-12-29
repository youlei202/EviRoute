"""Cross-width review quotas at the same gain or the same absolute score."""

from itertools import product
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from studies.repair_e16 import frontier as prior
from theory.risk import Risk, at_most_e, target_phase

CAPS = prior.ev.CAPS
# Exhausts all gains feasible for either comparator on this set of recordings.
MAX_TARGET = 56
FOCUS = ("spider", "32B")


def batches():
    """Read paired outputs, keeping the discovery and reserved batches distinct."""
    scores = {tuple(r[:4]): r[4] for r in prior.ev.records(prior.HERE / "data/masked.jsonl.gz")}
    for panel, model in product(prior.ev.PANELS, prior.tr.MODELS):
        rows = prior.histories(panel, model, scores)
        if panel == "reserved":
            continue  # no second width available
        initial = sum(r["I"] for r in rows)
        for cap in CAPS:
            batch, effects, upper = prior.at_cap(rows, cap)
            yield (panel, model, cap), batch, effects, upper, initial
    assert not scores


def stop_risks(effects, c):
    """The all-stop schedule makes no calls to retain beyond e."""
    return at_most_e(*effects, wins=0, target=c)


def percent(failure):
    return prior.pct(1 - failure)


def build():
    targets, curves = [], []
    for (panel, model, cap), batch, effects, upper, initial in batches():
        x = batch
        a, b = x.g_empty, x.g_other
        assert x.s <= MAX_TARGET and upper < MAX_TARGET
        for c in range(MAX_TARGET + 1):
            worst = Risk(x, effects[-1], target=c)
            k = worst.threshold()
            stop = stop_risks(effects, c)
            k_stop = prior.threshold(stop)
            row = dict(
                panel=panel,
                model=model,
                cap=cap,
                N=x.n,
                e=x.e,
                L=x.s - a,
                L_minus_b=x.s - a - b,
                s=x.s,
                U=upper,
                c=c,
                phase=target_phase(x, c) if c else "nonloss",
                K95_all=k,
                success_before_pct=percent(worst.loss(k - 1)) if k else None,
                success_at_pct=percent(worst.loss(k)) if k else None,
                stop_hits=initial,
                absolute_target=initial + c,
                K95_stop=k_stop,
                stop_before_pct=percent(stop[k_stop - 1]) if k_stop else None,
                stop_at_pct=percent(stop[k_stop]) if k_stop else None,
            )
            targets.append(row)
            if (panel, model) == FOCUS and c == 17:
                for quota in range(x.n + 1):
                    curves.append(
                        dict(
                            cap=cap,
                            c=c,
                            K=quota,
                            visible=min(quota, x.e),
                            retention_capacity=max(0, quota - x.e),
                            all_success_pct=percent(worst.loss(quota)),
                            stop_success_pct=percent(stop[min(quota, x.e)]),
                        )
                    )
    return {"targets": targets, "curves": curves}
