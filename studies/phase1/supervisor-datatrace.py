"""Structural control, no LLM and no paid endpoints.

Run: uv run --no-project --with duckdb==1.4.3 python supervisor-datatrace.py
Optional: --audit-release reads the public pinned tree and task JSON. No third-party
source is executed. All SQL below is independent, local and in memory.
"""
from collections import Counter
import json
import sys
from urllib.request import urlopen
import duckdb

SHA = "48a89e59b4aeef5a01d5ed68c1a1b4d4dc84a411"
REPO = "HKUSTDial/datatrace"
FAIL = "fct_orders__paid_amount_not_null"
ROOT = "table:raw_payments"
PATH = {ROOT, "test:" + FAIL, "model:fct_orders", "model:stg_payments"}
# Predeclared for ecom::null_injection across all placements of missing amounts.
# Assumes a known ecom schema. Neither column discovery nor arbitrary agents are tested.
WITNESS = """
    SELECT p.payment_id AS pid, p.order_id AS oid, p.amount_cents AS src,
           f.paid_amount AS dst, f.order_amount AS expected
    FROM raw_payments p JOIN fct_orders f USING(order_id)
    WHERE f.paid_amount IS NULL AND p.amount_cents IS NULL
    ORDER BY pid
"""

def audit_release():
    uri = f"https://api.github.com/repos/{REPO}/git/trees/{SHA}?recursive=1"
    tree = json.loads(urlopen(uri, timeout=30).read())
    assert tree["sha"] == SHA and not tree["truncated"]
    files = [r["path"] for r in tree["tree"] if r["type"]=="blob"]
    rows = {}
    for f in ("tasks", "incident_tasks", "birdwh_tasks", "corpus_manifest"):
        uri = f"https://raw.githubusercontent.com/{REPO}/{SHA}/data/{f}.jsonl"
        raw = urlopen(uri, timeout=30).read().decode()
        rows[f] = [json.loads(l) for l in raw.splitlines() if l.strip()]
    spec = next(r for r in rows["tasks"] if r["task_id"]=="ecom::null_injection")
    assert set(spec["gold"]["evidence_path"]) == PATH
    assert spec["gold"]["root_cause"]==dict(operator="null_injection",node=ROOT)
    return {
        "tree_entries":len(tree["tree"]), "files":len(files),
        "jsonl":{f:len(rr) for f,rr in rows.items()},
        "admitted":sum(bool(r["admitted"]) for r in rows["corpus_manifest"]),
        "entries_with_top_level_actions":sum("actions" in r for rr in rows.values() for r in rr),
        "trajectory_or_episode_named_files":[f for f in files if "traject" in f or "episode" in f],
    }

def execute():
    con = duckdb.connect(config={"threads":1})
    # Deterministic order/payment keys and cents from project_ecom.py.
    orders = [(i, 50.0 + 10*(i % 13)) for i in range(1,61) if i % 7]
    n = len(orders)
    assert n==52
    con.execute("CREATE TABLE paid_orders(order_id BIGINT, order_amount DOUBLE)")
    con.executemany("INSERT INTO paid_orders VALUES (?,?)", orders)
    con.execute("""CREATE TABLE pristine AS
        SELECT row_number() over(order by order_id) AS payment_id, order_id,
               order_amount*100 AS amount_cents FROM paid_orders""")
    # Keys all resolve exactly once in the customer dimension. Project away unrelated
    # columns. Neither the alarm nor the proof references those columns.
    def refresh():
        con.execute("""CREATE OR REPLACE TABLE stg_payments AS
            SELECT payment_id, order_id, amount_cents/100.0 AS amount FROM raw_payments""")
        con.execute("""CREATE OR REPLACE TABLE fct_orders AS
            SELECT o.order_id,o.order_amount,p.amount AS paid_amount
            FROM paid_orders o JOIN stg_payments p USING(order_id)""")
        assert con.execute("SELECT COUNT(*) FROM fct_orders").fetchone()[0]==n
    def failures():
        return con.execute("SELECT COUNT(*) FROM fct_orders WHERE paid_amount IS NULL").fetchone()[0]
    visits={"table:raw_payments", # inspect_schema, columns only
            "model:stg_payments", # read_file, logic only
            "model:fct_orders",   # read_file, logic only
            "test:"+FAIL}         # run_test, number of violations only
    assert len(visits & PATH)/len(PATH)==1
    out=[]
    for shift in range(n):
        # shift=0 is the public placement. Other shifts are constructed controls.
        con.execute("""CREATE OR REPLACE TABLE raw_payments AS
            SELECT payment_id,order_id,
                CASE WHEN (payment_id-1+?-?) % ? < 10 THEN NULL
                     ELSE amount_cents END AS amount_cents FROM pristine""", [n,shift,n])
        refresh()
        bad = failures()
        assert bad==10
        rows=con.execute(WITNESS).fetchall()
        assert len(rows)==bad and len(rows)<=30
        ids=[int(p) for p,o,src,dst,exp in rows]
        gold=sorted(1+(shift+i)%n for i in range(10))
        assert ids==gold
        for pid,oid,src,dst,exp in rows:
            assert src is None and dst is None
            assert orders[pid-1]==(oid,exp)
        # Isolated grader only. Use the fetched receipt to reconstruct, no gold input.
        con.executemany("UPDATE raw_payments SET amount_cents=? WHERE payment_id=? AND order_id=?",
                        [(exp*100,pid,oid) for pid,oid,src,dst,exp in rows])
        refresh()
        assert failures()==0
        assert con.execute("SELECT count(*) FROM (FROM raw_payments EXCEPT ALL FROM pristine)").fetchone()[0]==0
        out.append((bad,tuple(ids)))
    con.close()
    return dict(order_count=60, valid_orders=n, public_placement=list(out[0][1]),
                added_controls=n-1, distinct_failure_counts=len(set(x[0] for x in out)),
                distinct_payment_sets=len(set(x[1] for x in out)),
                four_read_coverage=len(visits & PATH)/len(PATH),
                four_read_rows_cost=n, four_read_returned_payment_ids=0,
                five_read_rows_cost=n*3, merged_query_rows=n*2,
                proof_replayed_and_cleared=len(out),
                agent_calls=0, measured_production_prices=False)

if __name__=="__main__":
    data = {"pinned_commit":SHA, "duckdb":duckdb.__version__, "local":execute()}
    if "--audit-release" in sys.argv: data["release"]=audit_release()
    print(json.dumps(data,ensure_ascii=False,indent=2))
