"""Time the scored-batch quota computation on Linux, without inference or I/O."""

import csv
import platform
import resource
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from frontier import early, frontier, query


def inputs():
    data = Path(__file__).parent / "data"
    fields = ("N", "p", "z", "ell", "a", "b", "loss_other")
    counts = defaultdict(Counter)
    with (data / "counts.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            key = row["panel"], row["model"], row["cap"]
            counts[key].update({k: int(row[k]) for k in fields})
    with (data / "targets.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            total = counts[row["panel"], row["model"], row["cap"]]
            expected = int(row["K95_all"] or total["N"] + 1)
            yield tuple(total[k] for k in fields) + (int(row["c"]),), expected


def run(batch):
    early.cache_clear()
    size = 0
    start = time.perf_counter_ns()
    for args, expected in batch:
        table = frontier(*args)
        if query(table, lambda k: k) != expected:
            raise AssertionError(args)
        size += len(table)
    elapsed = (time.perf_counter_ns() - start) / 1e9
    if size != 1077300:
        raise AssertionError(size)
    return elapsed


if __name__ == "__main__":
    if not sys.platform.startswith("linux") or not __debug__:
        raise SystemExit("Run on Linux with assertions enabled.")
    jobs = list(inputs())
    assert len(jobs) == 912
    print("CPython", platform.python_version(), platform.system(), platform.machine())
    runs = [run(jobs) for _ in range(7)]
    print("Seconds per sweep", *[f"{v:.6f}" for v in runs])
    print("Median seconds", f"{median(runs):.6f}")
    print(
        "Process peak RSS in MiB",
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
    )
