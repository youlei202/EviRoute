"""Fixed-plan replication and independent out-of-source stress test.
Downloads public upstream labels and sanitized tables into a temporary cache.
Does not redistribute raw CleanBench cell values. See external-plan.md.
"""
import argparse
import collections
import csv
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import urllib.request
import zipfile

from cases import ROOT, AUDIT, VERIFY, PREVIEW, FIELDS, execute, database, batches
from plans import SQL, paid_preview_rank, jdump

REV="692560977da274ea7de39b6abb163630c79487f7"
BASE=f"https://raw.githubusercontent.com/kckevinchen/cleanbenchfull/{REV}/"
HASHES={"release_manifest.json":"11d9465b692b5ca643ec5c3675921879ad8554004dd53311e11b3f30f2293743",
        "reference.json":"d805f4fd5314dc5ba18ce33d2fad21c7608786a31f678ea63cfd1cbb34156caa"}
CACHE=Path(tempfile.gettempdir())/("eviroute-cleanbench-"+REV[:12])
def sha(data): return hashlib.sha256(data).hexdigest()
def digest(obj): return sha(jdump(obj).encode())

def load(cache,rel,name,sha256):
    p=cache/name
    if not p.exists():
        blob=urllib.request.urlopen(BASE+rel+name,timeout=60).read()
        assert sha(blob)==sha256
        p.write_bytes(blob)
    blob=p.read_bytes()
    assert sha(blob)==sha256
    return blob

def fetch(cache):
    cache.mkdir(parents=True,exist_ok=True)
    release=json.loads(load(cache,"benchmark/","release_manifest.json",HASHES["release_manifest.json"]))
    ref=json.loads(load(cache,"reproducibility/table3/","reference.json",HASHES["reference.json"]))
    def read(name):return load(cache,"benchmark/",name,release["files"][name])
    def lines(name):return list(map(json.loads,read(name).decode().splitlines()))
    return (ref,lines("benchmark_cell.json"),lines("ignored.jsonl"),lines("neutral_cells.jsonl"),
            zipfile.ZipFile(io.BytesIO(read("sanitized_sources.zip"))))

def collection(cache,audit_counts):
    ref,labs,ignored,neutral,archive=fetch(cache)
    srcinfo=json.loads(archive.read("MANIFEST.json"))["sources"]
    mapping={v["source_path"]:k for k,v in ref["tables"].items()}
    assert len(mapping)==len(ref["tables"]) and set(mapping)==set(srcinfo)
    rowmap={a["path"]:a["exported_to_source"] for a in json.loads(archive.read("_ROW_MAP.json"))["sources"]}
    assert len(set(Path(k).name for k in srcinfo))==len(srcinfo)==1000
    assert len(labs)==2251 and sum(a["status"]=="error" for a in labs)==1409
    linked={(m["table"],m["local_row"],m["col"]) for g in ref["consistency_groups"] for m in g["members"]}
    immune=set(tuple(a) for a in ref["immune"])
    approved={(t["dataset"],t["row"],t["col"]):t["accepted"] for t in ref["targets"]}
    checks=collections.defaultdict(list)
    for k,item in enumerate(labs,1):checks[(item['dataset'],item['source'])].append((k,item))
    mask=collections.defaultdict(list)
    for z in ignored:mask[z["source"]].append(z)
    skip={(z["source"],z["row"],z["column"].strip()) for z in neutral if z["kind"]=="skip" and z["column"]}
    seen=set()
    for path,meta in srcinfo.items():
        tag,src=path.split("/")
        stem=mapping[path]
        raw=archive.read(path)
        assert sha(raw)==meta["sha256"]
        data=list(csv.reader(io.StringIO(raw.decode("utf-8-sig"),newline="")))
        head=[h.strip() for h in data.pop(0)]
        ids=rowmap.get(path,list(range(len(data))))
        assert len(data)==len(ids)==meta["rows"] and len(head)==meta["columns"]
        assert len(ids)==len(set(ids)) and all(len(r)==len(head) for r in data)
        counts=audit_counts[tag]
        counts["tables"]+=1
        counts["cells"]+=len(head)*len(data)
        counts["tail_cells"]+=len(head)*(len(data)%10)
        assigned=collections.defaultdict(list)
        for lineno,lab in checks[(tag,src)]:
            if lab["status"]=="error":counts["all_errors"]+=1
            if lab["row"] not in ids or lab["column"].strip() not in head:
                counts["unmapped_labels"]+=1
                continue
            j=head.index(lab["column"].strip())
            idx=ids.index(lab["row"])
            assigned[(idx,j)].append((lineno,lab))
            if idx>=len(data)//10*10:counts["tail_"+lab["status"]]+=1
            seen.add(lineno)
        for j,h in enumerate(head):
            for start in range(0,len(data)-9,10):
                coords=[(t,j) for t in range(start,start+10)]
                labels=[(t,k,lab) for t,_ in coords for k,lab in assigned[(t,j)]]
                errors=[z for z in labels if z[2]["status"]=="error"]
                counts["groups"]+=1
                if len(errors)!=1:
                    counts["multiple" if errors else "zero"]+=1
                    continue
                counts["single"]+=1
                pos,ln,lab=errors[0]
                if head.count(h)!=1:
                    counts["duplicate_column"]+=1
                    continue
                if len(labels)>1:
                    counts["ambiguity"]+=1
                    continue
                if any((stem,t,j) in linked for t,_ in coords):
                    counts["component"]+=1
                    continue
                def ignored_coord(t):
                    if (stem,t,j) in immune or (src,ids[t],h) in skip:return True
                    return any(m["scope"]=="csv" or
                              (m["scope"]=="columns" and m["column"].strip()==h) or
                              (m["scope"]=="rows" and m["row"]==ids[t]) for m in mask[src])
                if any(ignored_coord(t) for t,_ in coords):
                    counts["ignored"]+=1
                    continue
                fix=lab["corrected_value"]
                if isinstance(fix,list) and len(fix)==1:fix=fix[0]
                if not isinstance(fix,str) or approved.get((stem,pos,j))!=[fix]:
                    counts["no_unique_repair"]+=1
                    continue
                x=data[pos][j]
                if x.strip()!=str(lab["original_value"]).strip() or x==fix:
                    counts["unmatched_original"]+=1
                    continue
                counts["kept"]+=1
                # Assemble simulated review view only after external label eligibility is checked.
                rows=[(t-start+1,str(ids[t]),data[t][j],fix if t==pos else data[t][j],ids[t],None)
                      for t,_ in coords]
                anchor=src.split(".xlsx_")[0] if tag=="bing21_500" else src.split("_",1)[0]
                info=dict(dataset=tag,case_id=f"{tag}/{src}#column{j}/start{start}",
                          table=src,source_group=anchor,table_sha=meta["sha256"],
                          column=j,start=start,original_row=ids[pos],label_line=ln,
                          kind=lab["error_types"])
                # This witness is assembled independently from original coordinates and author labels.
                published=(pos-start+1,str(lab["row"]),x,fix,lab["row"],lab["row"])
                assert lab["source"]==src and lab["column"].strip()==h and lab["status"]=="error"
                yield info,rows,published,h
    assert len(seen)+sum(c["unmapped_labels"] for c in audit_counts.values())==len(labs)

def dropindex(rows):
    db=database(rows)
    db.executescript("PRAGMA query_only=OFF; DROP INDEX idx_val; PRAGMA query_only=ON;")
    return db

EDGES=[AUDIT+" ORDER BY d.val "+direction+" LIMIT 1" for direction in ("ASC","DESC")]
def test(info,rows,published,save_case=None,field=None):
    db=database(rows)
    preview,pc=execute(db,PREVIEW)
    assert len(rows)==len(preview)
    _,vc=execute(db,VERIFY,(1,))
    assert vc==19 and pc==len(rows)*4+7
    B=pc+vc
    assert B>=46
    modes={}
    def write(name,items,cost,trace,uncapped=None):
        assert cost<=B
        assert all(x==(s,i,a,b,z,z) for x in items for s,i,a,b,z,_ in [rows[x[0]-1]])
        # Compare full returned identity, value, correction and both original coordinates.
        got=published in items
        if got:
            fitted=[(published[3] if s==published[0] else x) for s,i,x,y,u,t in rows]
            assert fitted==[y for s,i,x,y,u,t in rows]
            assert sum(x!=y for s,i,x,y,u,t in rows)==1
        modes[name]=dict(F=int(got),cost=cost,slots=[r[0] for r in items],
                         receipt_sha=digest(items),calls=trace,uncapped=uncapped)
    # Fixed SQL statements. The second is always committed, even if the first found a witness.
    for name,conn in [("edges",db),("unindexed_edges",dropindex(rows))]:
        used=0
        items=[]
        trace=[]
        for sql in EDGES:
            if used>=B:break
            part,cost=execute(conn,sql,cap=B-used)
            used+=cost
            trace.append([cost,int(part is None)])
            if part is not None:items+=part
        full=sum(execute(conn,sql)[1] for sql in EDGES)
        if name=="edges":assert full==used==42 and len(items)==2
        write(name,items,used,trace,full)
        if conn is not db:conn.close()

    for name in ("full_join","all_pairs","early_join"):
        out,cost=execute(db,SQL[name],cap=B)
        full=execute(db,SQL[name])[1]
        write(name,out or [],cost,[[cost,int(out is None)]],full)

    def verify_plan(name,slots,paid_preview):
        bill=pc if paid_preview else 0
        trace=[[pc,0]] if paid_preview else []
        items=[]
        for s in slots:
            assert bill+vc<=B
            out,paid=execute(db,VERIFY,(s,))
            assert paid==vc
            bill+=paid
            trace.append([paid,0])
            items+=out
        write(name,items,bill,trace)

    verify_plan("first",list(range(1,B//vc+1)),False)
    verify_plan("delay",[1],True)
    obs=[dict(slot=s,observed=x) for s,x in preview]
    for name in ["rare","delegate"]:
        verify_plan(name,paid_preview_rank("flights",obs)[:1],True)
    if save_case:
        # Local-only optional tool simulator. Never put this in the distributed results.
        receipts=[]
        for s,*_ in rows:
            out,price=execute(db,VERIFY,(s,))
            assert price==vc
            s,i,x,y,u,v=out[0]
            receipts.append(dict(slot=s,id=i,observed=x,expected=y,citations=[f"source#{u}",f"review#{v}"]))
        save_case(dict(case_id=info["case_id"],dataset=info["dataset"],field=field,
                      locations=[dict(slot=s) for s,*_ in rows],budget=B,preview_cost=pc,verify_cost=vc,
                      preview=obs,verify=receipts))
    db.close()
    return dict(**info,budget=B,methods=modes,evidence_sha=digest(published),
                block_sha=digest([r[2] for r in rows]),target_slot=published[0])

def main(cache,localcases):
    out=[]
    counts=collections.defaultdict(collections.Counter)
    for tag in FIELDS:
        for key,rows in batches(tag).items():
            changed=[(s,i,x,y,u,u) for s,i,x,y,u,t in rows if x!=y]
            if len(changed)!=1:continue
            summary=dict(case_id=tag+"/"+key,dataset=tag,table=tag,source_group=tag,table_sha=tag)
            out.append(test(summary,rows,changed[0]))
    assert len(out)==70
    if localcases is not None:localcases.write_text("")
    def keep(c):
        with localcases.open("a") as f:print(jdump(c),file=f)
    for info,rows,anchor,field in collection(cache,counts):
        out.append(test(info,rows,anchor,keep if localcases else None,field))
    groups={}
    old_sha={r["block_sha"] for r in out[:70]}
    for tag in sorted(set(r["dataset"] for r in out)):
        ds=[r for r in out if r["dataset"]==tag]
        groups[tag]=dict(n=len(ds),tables=len(set(r["table"] for r in ds)),
                         source_groups=len(set(r["source_group"] for r in ds)),
                         table_sha=len(set(r["table_sha"] for r in ds)),
                         old_matches=sum(r["block_sha"] in old_sha for r in ds),
                         distinct_blocks=len(set(r["block_sha"] for r in ds)),
                         acceptance=counts.get(tag,{}),metrics={})
        for name in ds[0]["methods"]:
            records=[r["methods"][name] for r in ds]
            # One equal vote per table or source group.
            by=collections.defaultdict(list)
            for record,r in zip(records,ds): by[r["table"]].append(record["F"])
            by_id=collections.defaultdict(list)
            for record,r in zip(records,ds): by_id[r["source_group"]].append(record["F"])
            macro=lambda d:round(100*sum(sum(vals)/len(vals) for vals in d.values())/len(d),2)
            v=[u["uncapped"] for u in records if u["uncapped"] is not None]
            groups[tag]["metrics"][name]=dict(F=sum(a["F"] for a in records),
                mean_cost=round(sum(a["cost"] for a in records)/len(ds),2),
                macro_table_pp=macro(by),macro_source_pp=macro(by_id),
                interrupted=sum(any(c[1] for c in u["calls"]) for u in records),
                uncapped_range=[min(v),max(v)] if v else None)
    (ROOT/"crosscheck-ledger.jsonl").write_text("".join(jdump(x)+"\n" for x in out))
    (ROOT/"crosscheck.json").write_text(json.dumps(dict(sqlite=sqlite3.sqlite_version,source=REV,
        file_hashes=HASHES,sql=EDGES,groups=groups),indent=2,ensure_ascii=False)+"\n")

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--cache",type=Path,default=CACHE)
    cli.add_argument("--localcases",type=Path,default=None)
    args=cli.parse_args()
    main(args.cache,args.localcases)
