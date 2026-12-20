"""Post-hoc sensitivity to scan order and budget. Uses the corrected analysis cohort."""
import collections
import json
from cases import ROOT,execute,database
from plans import SQL
from crosscheck import CACHE,collection
def main(cache):
    published={z["case_id"]:z for z in map(json.loads,(ROOT/"crosscheck-ledger.jsonl").read_text().splitlines())}
    seen=collections.defaultdict(collections.Counter)
    audit=[]
    for info,rows,witness,field in collection(cache,seen):
        db=database(rows)
        orig=published[info["case_id"]]
        B=orig["budget"]
        assert B==66
        result={}
        for name,query,cap in [
                ("early",SQL["early_join"],B),
                ("reverse",SQL["full_join"]+" ORDER BY d.slot DESC LIMIT 1",B),
                ("full_more",SQL["full_join"],B+11)]:
            out,paid=execute(db,query,cap=cap)
            result[name]=dict(F=int(witness in (out or [])),paid=paid,interrupted=out is None)
        assert result["early"]["F"]==orig["methods"]["early_join"]["F"]
        audit.append(dict(case_id=info["case_id"],slot=witness[0],**result))
        db.close()
    assert len(audit)==265
    counts={mode:sum(i[mode]["F"] for i in audit) for mode in ["early","reverse","full_more"]}
    counts["changed"]=sum(i["early"]["F"]!=i["reverse"]["F"] for i in audit)
    bins=collections.defaultdict(list)
    for row in audit:bins[row["slot"]].append(row)
    summary={}
    for s,entries in bins.items():
        first=entries[0]
        assert all((first["early"],first["reverse"],first["full_more"])==(e["early"],e["reverse"],e["full_more"]) for e in entries)
        summary[s]=dict(n=len(entries),early=first["early"],reverse=first["reverse"],full_more=first["full_more"])
    (ROOT/"sensitivity.json").write_text(json.dumps({"totals":counts,"by_position":summary},indent=2)+"\n")
if __name__=="__main__":main(CACHE)
