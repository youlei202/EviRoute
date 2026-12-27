"""Reconstruct the analysis populations from per-request, SQL-free receipts."""
import gzip
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
STUDIES = HERE.parent / "studies"
sys.path.insert(0, str(STUDIES / "repair_e14"))

# Use the original scoring and paired database bootstrap implementations.
import score
from receipts import GROUPS
from cross import interval

LENGTHS = {"bird": (2048, 55), "spider": (2147, 40)}


def screen(record):
    """The first two distinct drafts must have succeeded with equal bags and widths."""
    pool = record["pool"]
    pair = len(pool) >= 2
    executed = pair and all(bag is not None for bag, _, _ in pool[:2])
    agree = executed and pool[0][:2] == pool[1][:2]
    if agree:
        assert pool[0][2] == pool[1][2]
    empty = agree and pool[0][2] == 0
    return dict(pair=pair, both=executed, agree=agree, empty=empty, nonempty=agree and not empty)


def shared_error(record):
    """An offline diagnostic. The nonempty condition is on the reference."""
    bags = [item[0] for item in record["pool"]]
    return (record["reference"] is not None and record["reference_rows"] > 0
            and not record["recoverable"] and len(bags) >= 2
            and None not in bags and len(set(bags)) == 1)


def decode(record, task):
    view = record[task]
    gold = record["reference"]
    hits = {}
    for arm, (answer, sql, tokens) in view["answers"].items():
        assert 0 <= sql <= 4 and tokens >= 0
        hits[arm] = dict(hit=int(gold is not None and answer == gold),
                         label=answer, sql=sql, tokens=tokens)
    p = view["prompts"]
    if task == "pair":
        assert not view["early"] and hits["I"]["sql"] == 2
        assert hits["I"]["label"] == record["pool"][0][0]
    if view["early"]:
        assert all(hits["safe_" + arm] == hits["I"] for arm in "QBC")
    for a, b in ("QB", "BC", "QC"):
        if p[a] == p[b]:
            assert hits[a]["label"] == hits[b]["label"]
    if view["kind"] != "set":
        assert p["Q"] == p["B"]
    assert view["max_chars"] < 5300
    return dict(id=record["id"], db=record["db"], source=record["source"], hits=hits,
                verified=int(gold is not None), strict_wrong=shared_error(record),
                kind=view["kind"], early=view["early"], max_chars=view["max_chars"],
                set_visible=int(p["Q"] != p["B"]), order_visible=int(p["B"] != p["C"]),
                visible=int(p["Q"] != p["C"]), repeated="R" in hits,
                same_action=view["same_action"], drift=record["replay_issue"])


def load(panel, model):
    path = HERE / "data" / f"{panel}_{model}.jsonl.gz"
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        records = [json.loads(line) for line in stream]
    assert (len(records), len({r["db"] for r in records})) == LENGTHS[panel]
    assert len({r["source"] for r in records}) == len(records)
    full, pairs = [], []
    for index, record in enumerate(records):
        assert record["id"] == index
        admission = screen(record)
        assert admission["agree"] == ("pair" in record)
        full.append(decode(record, "main"))
        if admission["agree"]:
            row = decode(record, "pair")
            row["empty"] = admission["empty"]
            if model == "Gemma31B":
                row["hits"]["fixed_qwen"] = {"hit": record["pair"]["fixed_qwen_hit"]}
            pairs.append(row)
    return records, full, pairs


def compare(rows, arm, base, adjusted=False):
    """Use one resampled database index for both arms, as in the original analysis."""
    c = score.compare(rows, arm, base)
    key = "9875" if adjusted else ""
    return dict(arm=arm, base=base, n=c["n"], before=c["before"], after=c["after"],
                gains=c["gain"], losses=c["loss"], net=c["after"] - c["before"],
                pp=c["pp"], confidence=98.75 if adjusted else 95,
                lower=c["lo" + key], upper=c["hi" + key])


def substitution(rows, protected):
    """Check both the net decomposition and the bound on gross gains."""
    out = score.structure(rows, protected)
    assert out["net"] == out["set_net"] + out["order_net"]
    assert out["set_gain"] <= out["max_recoverable"] <= out["active_set"] <= out["changed_set"]
    return out


def fixed_comparison(rows):
    differences = [score.hit(x, "C") - score.hit(x, "fixed_qwen") for x in rows]
    return interval(differences, [x["db"] for x in rows])
