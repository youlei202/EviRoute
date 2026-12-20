"""Offline loading of an upstream dbt model and its four pinned staging tables.

All source and data files are verified before executing SQL. Only literal dbt
source/ref bindings are substituted. The original final CTEs remain in the
returned statement; no candidate, expected count or precomputed branch is loaded.
"""

import csv
import io
import os
import tarfile
from hashlib import sha256
from pathlib import Path

REPOSITORY = "bijilsubhash/jaffle-beans"
COMMIT = "57c88bdf4d3a100eb02eac56f8556bceed3dec47"
ROOT = "jaffle_beans/"
CACHE = Path(__file__).resolve().parents[1] / "local/t73-data/jaffle-beans.tar.gz"
MODEL = "models/intermediate/int_orders_enriched.sql"
SHA256 = {
    "models/intermediate/_intermediate.yml": "f2804c2fd1e6bbb7064a60a2503a701768f568e2ac14d5e5ce82504165b00a93",
    MODEL: "679e4005c3cec0cf9177d160c67d15c4367a0b58f5cf6c3038c7969a371ffcb7",
    "models/staging/_staging.yml": "2e0bcb51a58fd0cff67424d39b06069d74e214a86fac5c440a8b51d7947aaefa",
    "models/staging/stg_order_items.sql": "0f42b7514444803f406daf7648958da90f483a1c6c3331613b2232ba0cc7b724",
    "models/staging/stg_orders.sql": "2db33f85c502a0a3b689331673380b9ea78ccb7c8cf1cd6ab9d3ff1c5fcfa84a",
    "models/staging/stg_payments.sql": "ecd3b653d0f26831b9732c06c85f50adb2b0c6eef3576556f986f8e457ee5898",
    "models/staging/stg_products.sql": "ccdbd3d82aa8070055ef932d2539b423430d97ebc93c06e2c62fd76fae04d2fe",
    "seeds/raw_order_items.csv": "1952e35b26d9b02e204a09aeda9310dc375b624edbd378518bd27c742a9a7626",
    "seeds/raw_orders.csv": "472dac8efa369729f8553ee68576e37b4d78ccb98b7032648cc490e45ab4fa47",
    "seeds/raw_payments.csv": "8c64c7a7b63fdb0705b585dcc8be54d9a4376e50012c48321e54f7d443d2c7cc",
    "seeds/raw_products.csv": "fc0fcbb73b7a45b83333e8f041264b66b0f181f15ffdcb58eb5f3200f0fe525c",
}
STAGING = ("orders", "order_items", "products", "payments")


def sources():
    archive = Path(os.environ.get("EVIROUTE_BEANS_ARCHIVE", CACHE))
    if not archive.is_file():
        raise FileNotFoundError(
            "Set EVIROUTE_BEANS_ARCHIVE to the pinned public archive"
        )
    data = {}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            _, _, rel = member.name.partition("/")
            if not rel.startswith(ROOT):
                continue
            key = rel.removeprefix(ROOT)
            if key not in SHA256:
                continue
            if key in data or not member.isfile() or member.size > 1_000_000:
                raise ValueError(f"invalid dbt input: {key}")
            raw = tar.extractfile(member).read()
            if sha256(raw).hexdigest() != SHA256[key]:
                raise ValueError(f"dbt input drift: {key}")
            data[key] = raw.decode()
    if data.keys() != SHA256.keys():
        raise ValueError("incomplete dbt archive")
    return data


def seed_type(col):
    if col.endswith("_id") or col == "quantity":
        return "BIGINT"
    if col in {"is_online", "is_available"}:
        return "BOOLEAN"
    # Source timestamp and decimal fields are cast explicitly by staging SQL.
    return "VARCHAR"


def load(db) -> tuple[str, str, tuple[str, ...]]:
    """Install only the four stg_* inputs in a fresh DuckDB connection."""
    data = sources()
    sql = data[MODEL]
    for suffix in STAGING:
        raw, stage = f"raw_{suffix}", f"stg_{suffix}"
        rows = csv.reader(io.StringIO(data[f"seeds/{raw}.csv"]))
        columns = next(rows)
        vectors = list(zip(*rows, strict=True))
        if len(vectors) != len(columns) or any("" in values for values in vectors):
            raise ValueError("unexpected seed shape")
        fields = ", ".join(f'unnest(?::{seed_type(c)}[]) AS "{c}"' for c in columns)
        db.execute(f"CREATE TEMP TABLE {raw} AS SELECT {fields}", vectors)
        try:
            src = "{{ source('raw', '" + raw + "') }}"
            body = data[f"models/staging/{stage}.sql"].replace(src, raw)
            db.execute(f"CREATE TABLE {stage} AS {body}")
        finally:
            db.execute(f"DROP TABLE {raw}")
        sql = sql.replace("{{ ref('" + stage + "') }}", stage)
    return sql, "stg_orders", ("order_id",)
