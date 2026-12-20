"""Trace the B/C differences to the recorded evidence and the original submission."""

import csv
import sys
from collections import Counter

sys.dont_write_bytecode = True
import compare
from phase5_review import load, require

D = compare.D


def get(s, k):
    return int(votes.get((s, k), scores[s]["lower"][k]))


scores, keys, packets = load()
votes = {}
for i in "12":
    seen = {}
    with (D / "reviewers" / i / "votes.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            anon = r["id"]
            require(anon not in seen, anon)
            seen[anon] = 1
            if r["cited"] == "1":
                ids = set(map(int, r["supporting_tool_ids"].split()))
                require(ids and ids <= set(packets[i][anon]["citations"]), anon)
            for col, key in [("first", "first"), ("F", "F"), ("cited", "citations_ok")]:
                ident = (keys[i][anon], key)
                v = int(r[col])
                require(votes.setdefault(ident, v) == v, ident)
                if key not in scores[ident[0]]["pending"]:
                    require(scores[ident[0]]["lower"][key] == v, ident)
    require(seen.keys() == keys[i].keys(), i)
require(len(votes) == 705, "incomplete")
pairs = []
for slot, r in scores.items():
    if r["arm"] != "B":
        continue
    rec = {k: r[k] for k in ("panel", "model", "state", "seed")}
    for arm in "BC":
        s = slot[:-1] + arm
        rec[arm + "_slot"] = s
        for k in ("first", "F", "citations_ok", "decision_ok", "valid_ok"):
            rec[arm + "_" + k] = get(s, k)
        rec[arm + "_Y"] = int(
            all(get(s, k) for k in ("citations_ok", "decision_ok", "valid_ok"))
        )
        require(rec[arm + "_Y"] <= get(s, "F"), s)
    if rec["C_Y"] == rec["B_Y"]:
        rec["outcome"] = "双方结案" if rec["B_Y"] else "双方未结案"
    else:
        win = "C" if rec["C_Y"] else "B"
        lose = "B" if win == "C" else "C"
        lost = [
            name
            for k, name in [
                ("decision_ok", "方向"),
                ("valid_ok", "合格集合"),
                ("citations_ok", "引用"),
            ]
            if not rec[lose + "_" + k]
        ]
        rec["outcome"] = (
            ("双方查齐" if rec[lose + "_F"] else "仅" + win + "查齐")
            + "，仅"
            + win
            + "结案。"
            + lose
            + "未通过"
            + "、".join(lost)
        )
    pairs.append(rec)
require(len(pairs) == 138, "pair count")
for m in ("Qwen3.6-27B", "gpt-oss-120b"):
    print(
        m,
        Counter(
            r["outcome"] for r in pairs if r["model"] == m and r["panel"] == "main"
        ),
    )
path = D / "audit" / "paired_detail.csv"
if path.exists():
    with path.open(encoding="utf-8-sig") as f:
        require(
            list(csv.DictReader(f))
            == [{k: str(v) for k, v in r.items()} for r in pairs],
            "file differs",
        )
else:
    compare.write_csv(path, pairs)
