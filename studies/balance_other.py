"""One-day parcel returns at a network of service counters."""

from collections import Counter
from itertools import pairwise
from random import Random

CASES = ("birch", "maple", "willow")


def initial():
    return {
        "alert": (
            "The parcel returns total in daily_returns for 13 November 2026 "
            "disagrees with the signed receipt book. Several SQL files feed this report."
        ),
        "task": (
            "Which parts of production should the returns desk follow up with, and why? "
            "Identify every step that changed the number of copies of any return. "
            "For each, report separately how many copies went missing and how many "
            "extra copies appeared compared with its input. Use the signed book as "
            "the baseline for the incoming file. Count changes for each return before "
            "adding them up, even if the total stayed flat or a later step reversed "
            "a change. Also report how many missing and extra copies remain in the "
            "published total compared with the book. No fixes are needed."
        ),
        "catalog": {
            "counter_duties": "desk_no INT, clerk_no INT",
            "signed_book": "receipt_no INT, parcel_no INT",
            "carrier_runs": "operator_no INT, van_no INT",
            "size_tariffs": "band_no INT, fee_pence INT",
            "intake_lines": (
                "receipt_no INT, counter_no INT, carrier_no INT, size_no INT, "
                "scan_grade INT, bag_sealed INT"
            ),
        },
        "files": {
            "scanned_returns": "SELECT * FROM intake_lines WHERE scan_grade > 0",
            "priced_returns": (
                "SELECT l.* FROM scanned_returns l INNER JOIN size_tariffs r "
                "ON l.size_no = r.band_no"
            ),
            "staffed_returns": (
                "SELECT l.* FROM scanned_returns l INNER JOIN counter_duties r "
                "ON l.counter_no = r.desk_no"
            ),
            "sealed_returns": "SELECT * FROM staffed_returns WHERE bag_sealed = 1",
            "routed_returns": (
                "SELECT l.* FROM sealed_returns l INNER JOIN carrier_runs r "
                "ON l.carrier_no = r.operator_no"
            ),
            "daily_returns": "SELECT COUNT(*) AS parcel_returns FROM routed_returns",
        },
        "contracts": [
            "Each accepted parcel return must contribute exactly once to the day's total.",
            (
                "The signed_book is independent and records every valid return once, "
                "with a unique, non-null receipt identifier."
            ),
            (
                "The incoming file intake_lines can contain several lines for one return. "
                "Every line has a non-null receipt identifier recorded in the signed book."
            ),
            "All tables are complete snapshots for the same business day at the same cutoff.",
            (
                "The published total comes live from the installed daily_returns view. "
                "All listed tables and views are available for read-only inspection."
            ),
        ],
    }


def _data(case):
    if case not in CASES:
        raise ValueError(case)
    rng = Random(131126)
    receipts = rng.sample(range(100000, 900000), 480)
    book = [(receipt, 20000 + i) for i, receipt in enumerate(receipts)]
    failed_desk = {"birch": None, "maple": 7, "willow": 23}[case]
    lines = []
    for i, receipt in enumerate(receipts):
        desk, carrier = divmod(i, 12)
        if desk == 7 and case != "maple":
            continue
        copies = 2 if desk == 16 and case != "maple" else 1
        for copy in range(copies):
            failed = desk == failed_desk or (case == "birch" and copy == 1)
            grade = (None if carrier % 3 else 0) if failed else 1 + i % 5
            sealed = (None if carrier % 2 else 0) if desk == 32 else 1
            lines.append((receipt, 100 + desk, 20 + carrier, 1 + i % 7, grade, sealed))
    rng.shuffle(lines)

    # In maple the extra duty is at a counter with no passing scans.
    duties = [(100 + desk, 400 + desk) for desk in range(40)]
    if case == "maple":
        duties.append((107, 521))
    else:
        duties.remove((111, 411))
        duties.append((128, 521))
    runs = [(20 + carrier, 600 + carrier) for carrier in range(12)]
    if case == "maple":
        runs.remove((24, 604))
        runs.append((29, 710))
    tariffs = [(band, 25 * band) for band in range(1, 7)] + [(4, 120)]
    return {
        "signed_book": book,
        "intake_lines": lines,
        "counter_duties": duties,
        "carrier_runs": runs,
        "size_tariffs": tariffs,
    }


def setup(con, case):
    data = _data(case)
    for name, columns in initial()["catalog"].items():
        con.execute(f"CREATE TABLE {name} ({columns})")
        rows = data[name]
        marks = ", ".join("?" for _ in rows[0])
        con.executemany(f"INSERT INTO {name} VALUES ({marks})", rows)


def _counts(case):
    data = _data(case)
    counts = {"signed_book": Counter(receipt for receipt, _ in data["signed_book"])}
    for name in (
        "intake_lines",
        "scanned_returns",
        "staffed_returns",
        "sealed_returns",
        "routed_returns",
    ):
        counts[name] = Counter()
    duties = Counter(desk for desk, _ in data["counter_duties"])
    runs = Counter(carrier for carrier, _ in data["carrier_runs"])
    for receipt, desk, carrier, _, grade, sealed in data["intake_lines"]:
        counts["intake_lines"][receipt] += 1
        if grade is None or grade <= 0:
            continue
        counts["scanned_returns"][receipt] += 1
        copies = duties[desk]
        counts["staffed_returns"][receipt] += copies
        if sealed == 1:
            counts["sealed_returns"][receipt] += copies
            counts["routed_returns"][receipt] += copies * runs[carrier]
    return counts


def _delta(before, after):
    return sum((before - after).values()), sum((after - before).values())


def truth(case):
    counts = _counts(case)
    return {b: _delta(counts[a], counts[b]) for a, b in pairwise(counts)}


def final_truth(case):
    counts = _counts(case)
    return _delta(counts["signed_book"], counts["routed_returns"])
