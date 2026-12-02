"""Rebuild the observation banks with the upstream DataTrace warehouse."""

import json
import random
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd
import sqlglot
from pilot.pipeline import Warehouse
from pilot.project_warehouse import build_pipeline, warehouse_faults
from pilot.tasks import make_task
from sqlglot import exp

from .experiment import SHARDS, SPLITS


ALERT = "fct_invoices__paid_le_invoiced"


def duplicate_report(connection, table):
    return tuple(connection.execute(f"""
        SELECT payment_id, count(*) FROM {table}
        GROUP BY payment_id HAVING count(*) > 1 ORDER BY payment_id
    """).fetchall())


def original_alert_pair():
    outcomes = []
    for name in ("duplicate_pk", "incorrect_join_key"):
        fault = next(item for item in warehouse_faults() if item.operator == name)
        task = make_task(build_pipeline(), fault, name)
        assert task.symptom_text == [f"Test FAILED: {ALERT}"]
        database = task.new_warehouse()
        try:
            duplicates = duplicate_report(database.con, "raw_payments")
            net = database.con.execute("""
                SELECT sum(paid_amount - invoice_amount) FROM fct_invoices
            """).fetchone()[0]
            model = task.faulted.model("int_invoice_payments")
            sql = task.faulted.compiled_sql(model)
            join = next(sqlglot.parse_one(sql).find_all(exp.Join)).args["on"]
            prediction = "duplicate_pk" if join.this.name == "invoice_id" else "incorrect_join_key"
            outcomes.append({"cause": name, "alert": ALERT,
                             "duplicate_rows": sum(count - 1 for _, count in duplicates),
                             "net_paid_minus_invoiced": net, "join_condition": join.sql(),
                             "fixed_sql_correct": int(prediction == name)})
        finally:
            database.close()
    return outcomes


def partition_case(seed: int):
    rng = random.Random(seed)
    pipeline = build_pipeline()
    payments = pipeline.seeds["raw_payments"].copy()
    customers = pipeline.seeds["raw_customers"].set_index("customer_id")["country_code"]
    invoices = pipeline.seeds["raw_invoices"].set_index("invoice_id")
    payment_region = payments["invoice_id"].map(invoices["customer_id"].map(customers))
    partial_rate = {shard: rng.uniform(0, 0.65) for shard in SHARDS}

    paid_in_full = []
    for index, row in payments.iterrows():
        if rng.random() < partial_rate[payment_region[index]]:
            payments.at[index, "amount_cents"] = round(row.amount_cents * rng.uniform(.25, .85))
        else:
            paid_in_full.append(index)

    root = rng.choice(SHARDS)
    eligible = [index for index in paid_in_full if payment_region[index] == root]
    if not eligible:
        eligible = list(payment_region[payment_region == root].index)
    chosen = rng.choice(eligible)
    invoice = payments.at[chosen, "invoice_id"]
    payments.at[chosen, "amount_cents"] = invoices.at[invoice, "amount_cents"]
    payment_id = int(payments.at[chosen, "payment_id"])
    pipeline.seeds["raw_payments"] = pd.concat([payments, payments.loc[[chosen]]], ignore_index=True)

    database = Warehouse(pipeline)
    try:
        result = database.build()
        assert result.error is None and result.failing_tests == [ALERT], (seed, result)
        summary = database.con.execute("""
            SELECT country,
                   sum(CAST(round((paid_amount - invoice_amount) * 100) AS BIGINT)),
                   count(*) FILTER (WHERE paid_amount > invoice_amount + 0.01)
            FROM fct_invoices GROUP BY country
        """).fetchall()
        proofs = {}
        for shard in SHARDS:
            database.con.execute(f"""
                CREATE TABLE ledger_{shard} AS
                SELECT p.* FROM raw_payments p
                JOIN raw_invoices i USING (invoice_id)
                JOIN raw_customers c USING (customer_id)
                WHERE c.country_code = ?
            """, [shard])
            proofs[shard] = duplicate_report(database.con, f"ledger_{shard}")
        assert [shard for shard, rows in proofs.items() if rows] == [root]
        assert duplicate_report(database.con, "raw_payments") == proofs[root] == ((payment_id, 2),)
        return {"seed": seed, "root_shard": root, "payment_id": payment_id,
                "monitor": {country: net_cents / 100 for country, net_cents, _ in summary},
                "overpaid_by_shard": {country: count for country, _, count in summary},
                "proofs": proofs}
    finally:
        database.close()


def generate_banks(directory: Path, workers: int):
    directory.mkdir(parents=True, exist_ok=True)
    pair = directory / "original_alert_pair.json"
    pair.write_text(json.dumps(original_alert_pair(), indent=2) + "\n", encoding="utf-8")
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for split, (first, count) in SPLITS.items():
            cases = pool.map(partition_case, range(first, first + count), chunksize=4)
            path = directory / f"{split}.jsonl"
            with path.open("w", encoding="utf-8") as stream:
                for case in cases:
                    stream.write(json.dumps(case, sort_keys=True) + "\n")
