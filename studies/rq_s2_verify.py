"""Rebuild the S2 summary from the saved records without a database or model."""
import csv
import hashlib
import io
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT/"results/studies"
OUT = BASE/"rq_supplement_v1_s2"
PLANS = ("shared_cte", "shared_outer")


def read(p):
    return json.loads(p.read_bytes())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def rows(p):
    with p.open() as f:
        return list(csv.DictReader(f))


def emit(name, data):
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=list(data[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(data)
    path = OUT/name
    if sys.argv[1:]:
        with path.open("x") as f:
            f.write(output.getvalue())
    assert path.read_bytes() == output.getvalue().encode()


def bag_counts(req, world):
    # Independently enumerate actual rows for the two-key worlds, including padding.
    out = []
    for change in (0,1,2):
        missing = extra = 0
        for key in ("0","1"):
            bag = [()]
            for pos,branch in enumerate("xy",1):
                matches = list(range(int(world[branch+key])))
                if not matches and ((req[pos]=="L") != (pos==change)):
                    matches = [None]
                bag = [row+(v,) for row in bag for v in matches]
            missing += int(not bag)
            extra += max(len(bag)-1,0)
        out.append([missing,extra])
    return out


def nodes(tree):
    for node in tree:
        yield node
        yield from nodes(node["children"])


def verify():
    env = read(OUT/"environment.json")
    assert digest((BASE/"rq_supplement_v1/SHA256SUMS").read_bytes()) == env["registration"]
    for name,h in env["sources"].items():
        assert digest((ROOT/"studies"/(name+".py")).read_bytes()) == h
    worlds = {r["world"]:r for r in rows(BASE/"phase5_design/worlds.csv")}
    cases = {(r["request"],s):r["panel"] for r in rows(BASE/"rq_supplement_v1/rq1.csv")
             for s in r["states"].split("|")}
    old = read(BASE/"phase5_rq2/verified.json")
    ref = read(BASE/"phase5_rq1/reference.json")
    groups = {panel:Counter() for panel in ("main","sensitivity","mechanism")}
    evidence, seen, archived = [],set(),set()
    for line in (OUT/"checks.jsonl").read_text().splitlines():
        r = json.loads(line)
        req,s = r["request"],r["state"]
        assert (req,s) not in seen
        seen.add((req,s))
        panel=cases[req,s]
        n, labels = r["n"], r["labels"]
        count = len(labels)
        assert labels[0]=="current" and len(set(labels))==count==len(ref["versions"][req])
        truth = ref["states"][req][s]
        assert truth["n"]==n
        if s in worlds:
            assert truth["after"]==bag_counts(req,worlds[s])
        else:
            assert old[s]["receipt"]==r["oracle"] and old[s]["feasible"]==r["feasible"]
        assert [r["oracle"][k]["after"] for k in labels]==truth["after"]
        good=[k for k,x in zip(labels[1:],truth["after"][1:],strict=True) if x==[0,0]]
        assert r["feasible"]==good
        planned = s if s in old else "W000"
        file = OUT/"plans"/f"{req}-{planned}.json"
        archived.add(file)
        saved = read(file)
        assert set(r["reports"])==set(PLANS)
        c=groups[panel]
        c.update(bindings=1,versions=count,key_versions=n*count,
                 empty_versions=sum(m==n for m,x in truth["after"]),
                 extra_versions=sum(x>0 for m,x in truth["after"]),
                 mixed_versions=sum(m>0 and x>0 for m,x in truth["after"]),
                 no_valid_change=int(not good))
        for k,v in r['coverage'].items():
            c[k.removesuffix("_rows")+"_bindings"] += int(bool(v))
        row=dict(panel=panel,request=req,state=s,keys=n,versions=count,passing="|".join(good))
        for p in PLANS:
            data = r["reports"][p]
            for field in ("sql","detail"):
                assert digest(saved["generated"][p][field].encode())==data[field+"_sha256"]
            assert data["receipt"]==r["oracle"] and data["feasible"]==good
            assert data["receipt_ok"] and data["ok"] and "error" not in data
            stats=data["keys"]
            units=n*count if p=="shared_cte" else n
            assert stats["total"]==stats["matched"]==stats["expected"]==units
            assert stats["ok"] and stats["comparisons"]==n*count
            row[p+"_key_versions"]=stats["comparisons"]
            explain=data["explain"]
            if s==planned:
                tree=list(nodes(saved["physical"][p]))
                assert sum(v["name"]=="HASH_JOIN" for v in tree)==explain["hash_joins"]
                if p=="shared_cte":
                    idx,=[v["extra_info"]["Table Index"] for v in tree if v["name"]=="CTE"
                          and v["extra_info"]["CTE Name"]=="__rq_shared_counts"]
                    assert sum(v["name"]=="CTE_SCAN" and v["extra_info"]["CTE Index"]==idx
                               for v in tree)==explain["materialized"][0]["scans"]
            if p=="shared_cte":
                row["shared_cte_scans"]=explain["materialized"][0]["scans"]
                assert len(explain["materialized"])==1 and row["shared_cte_scans"]==count
            else:
                row["shared_outer_hash_joins"]=explain["hash_joins"]
                assert explain["hash_joins"]==count-1
        evidence.append(row)
    assert seen==set(cases) and len(seen)==1047
    assert archived==set((OUT/"plans").glob("*.json")) and len(archived)==27
    assert sum(c["versions"] for c in groups.values())==3148
    emit("bindings.csv",evidence)
    emit("summary.csv",[dict(panel=k,**v) for k,v in groups.items()])
    print("Per plan:",len(seen),"bindings, 3148 versions,",
          sum(c["key_versions"] for c in groups.values()),"key-version comparisons")


if __name__=="__main__":
    if not __debug__ or sys.argv[1:] not in ([],["--create"]):
        raise SystemExit("Run with assertions enabled. --create writes tables once.")
    verify()
