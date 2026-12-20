"""Independent Northwind development fixture. Never execute downloaded programs."""

import csv
import io
import json
import re
import subprocess
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

REV = "2ae63543fe39365e812088902d32664291f7426d"
ROOT = Path(__file__).resolve().parents[1] / "local/field-data/trade"
ARCHIVE = ROOT / (REV + ".zip")
URL = f"https://codeload.github.com/luc-dt/sql-northwind-traders/zip/{REV}"
EXPECTED = {
    "northwind.sql": "0ee30c01ba282f7194f38bf7f99cd6be0470b7ee5f67d0f7ca41fb058d735e0c",
    "queries.sql": "9dd19450e7ab0ba44c05974484ff558ba1749cf608d0a1b06f3654e8ec286047",
    "dashboard.py": "2548f4aba816fa1b406e0a68e4b5352f55de2b94f9de84e11650e88fc8b2d5ee",
    "analysis.md": "28598a48528a77957cb2ca608b80a1d7f2369dd974dd69ab71a6e4703017d7c1",
}


def _check(data):
    result = {}
    with ZipFile(io.BytesIO(data)) as z:
        for k, checksum in EXPECTED.items():
            raw = z.read(f"sql-northwind-traders-{REV}/{k}")
            if sha256(raw).hexdigest() != checksum:
                raise ValueError(f"Unexpected upstream bytes for {k}")
            result[k] = raw.decode("utf-8")
    return result


def fetch():
    ROOT.mkdir(exist_ok=True, parents=True)
    if not ARCHIVE.exists():
        data = subprocess.check_output(
            ["curl", "-fsSL", "--max-time", "120", "--retry", "2", URL]
        )
        _check(data)
        ARCHIVE.write_bytes(data)
    _check(ARCHIVE.read_bytes())


@lru_cache(maxsize=1)
def _files():
    return _check(ARCHIVE.read_bytes())


def _rows(table):
    prefix = f"INSERT INTO {table} VALUES ("
    for line in _files()["northwind.sql"].splitlines():
        if line.startswith(prefix) and line.endswith(");"):
            yield next(
                csv.reader(
                    [line[len(prefix) : -2]], quotechar="'", skipinitialspace=True
                )
            )


def views():
    files = _files()
    script = files["queries.sql"]
    result = {
        "order_values_report": script[script.index("WITH OrderValues AS (") :]
        .split(";", 1)[0]
        .strip()
    }
    for view, var in [
        ("account_overview", "QUERY_CUSTOMER_ORDERS"),
        ("monthly_sales", "QUERY_MONTHLY_SALES"),
        ("monthly_growth", "QUERY_MOM_GROWTH"),
    ]:
        match = re.search(
            "^" + var + ' = """(.*?)"""',
            files["dashboard.py"],
            re.MULTILINE | re.DOTALL,
        )
        if not match:
            raise ValueError("dashboard query not found")
        result[view] = match[1].strip().removesuffix(";")
    return result


def setup(db):
    # Same PostgreSQL types for the numeric inputs. Bind projected values,
    # excluding unrelated contact and shipment details from the seed.
    db.execute("CREATE TABLE customers(customer_id VARCHAR,company_name VARCHAR)")
    db.execute(
        "CREATE TABLE orders(order_id SMALLINT,customer_id VARCHAR,order_date DATE)"
    )
    db.execute(
        "CREATE TABLE order_details(order_id SMALLINT,product_id SMALLINT,unit_price REAL,quantity SMALLINT,discount REAL)"
    )
    for table, indexes in [
        ("customers", (0, 1)),
        ("orders", (0, 1, 3)),
        ("order_details", (0, 1, 2, 3, 4)),
    ]:
        cols = list(zip(*([r[i] for i in indexes] for r in _rows(table)), strict=True))
        db.execute(
            f"INSERT INTO {table} SELECT " + ", ".join(["unnest(?)"] * len(cols)),
            list(map(list, cols)),
        )
    for n, q in views().items():
        db.execute(f"CREATE VIEW {n} AS {q}")


def questions():
    value = (
        "Net sales are merchandise at the order's unit prices and quantities, "
        "after each line's fractional discount. Exclude freight. Use order dates."
    )
    return {
        "q1": {
            "task": (
                "Two 'Above Average' reports are circulating for the loyalty mailing. "
                "Sales exported every distinct customer with at least one order tagged "
                "'Above Average' in the order values report. How many qualifying customers "
                "are missing from that export and how many extra customers does it contain? "
                "Return those counts, in that order."
            ),
            "contract": (
                value
                + " The mailing uses the account overview's definition. A customer qualifies "
                "if the average net value of their own orders exceeds the company-wide "
                "average net order value. The entire extract is in scope. Use one entry per "
                "customer_id and no rounding before comparison."
            ),
        },
        "q2": {
            "task": (
                "The monthly growth panel shows an abrupt fall in May 1998. Finance needs "
                "the April minus May net sales shortfall in dollars for the extract as "
                "displayed and then for equal calendar windows, in that order. Return two "
                "signed integers, each rounded once to the nearest dollar after subtraction."
            ),
            "contract": (
                value
                + " Only orders recorded in this extract count. For equal windows take "
                "each month from day one through the day number of the last order recorded "
                "in May 1998, inclusive. Do not extrapolate sales."
            ),
        },
        "q3": {
            "task": (
                "The monthly growth panel shows May 1998 trailing April. Can the director "
                "certify from this extract alone that net sales for the full calendar "
                "month of May actually finished below April's?"
            ),
            "contract": (
                value
                + " April is closed. The file contains all orders through its last "
                "observed order date. There is no later close statement or other order "
                "history, and no contractual ceiling on daily sales."
            ),
        },
    }


def _facts():
    customers = {c[0] for c in _rows("customers")}
    orders = {r[0]: (r[1], date.fromisoformat(r[3])) for r in _rows("orders")}
    totals = defaultdict(Decimal)
    for o, _, price, quantity, discount in _rows("order_details"):
        totals[o] += Decimal(price) * int(quantity) * (1 - Decimal(discount))
    if len(customers) != 91 or len(orders) != 830 or set(totals) != set(orders):
        raise ValueError("Unexpected order coverage")
    if not all(c in customers for c, _ in orders.values()):
        raise ValueError("Unmatched buyer")
    avg = sum(totals.values()) / len(totals)
    accounts = defaultdict(list)
    export = set()
    above = set()
    for o, (c, _) in orders.items():
        accounts[c].append(totals[o])
        if totals[o] > avg:
            above.add(int(o))
            export.add(c)
    mailing = {
        c for c, amounts in accounts.items() if sum(amounts) / len(amounts) > avg
    }
    cutoff = max(day for _, day in orders.values())

    def shortfall(through):
        delta = sum(
            totals[o] * (1 if dt.month == 4 else -1)
            for o, (_, dt) in orders.items()
            if dt.year == 1998 and dt.month in (4, 5) and dt.day <= through
        )
        return int(delta.to_integral_value(rounding=ROUND_HALF_UP))

    return export, mailing, above, cutoff, (shortfall(31), shortfall(cutoff.day))


def truth():
    export, mailing, _, cutoff, amounts = _facts()
    if cutoff >= date(1998, 5, 31) or amounts[0] <= 0:
        raise ValueError("Unresolved close unsupported")
    return {
        "q1": (len(mailing - export), len(export - mailing)),
        "q2": amounts,
        "q3": (
            "The extract ends before May closes. With no more orders May finishes below "
            "April. Sufficient subsequent sales would reverse that answer without changing "
            "the extract. Need the remaining May orders or a certified month-end total."
        ),
    }


def replay():
    return {
        "q1": """WITH target AS (
            SELECT customer_id FROM account_overview WHERE value_category='Above Average'),
            delivered AS (
            SELECT DISTINCT customer_id FROM order_values_report WHERE "Value Category"='Above Average')
            SELECT (SELECT count(*) FROM (SELECT * FROM target EXCEPT SELECT * FROM delivered)),
                   (SELECT count(*) FROM (SELECT * FROM delivered EXCEPT SELECT * FROM target))""",
        "q2": """WITH last_day_number AS (
            SELECT max(day(order_date)) AS n FROM orders WHERE year(order_date)=1998 AND month(order_date)=5),
            shortfalls AS (
            SELECT day(o.order_date) AS d,
                CASE WHEN month(o.order_date)=4 THEN 1 ELSE -1 END * r."Order Value" AS v
            FROM orders o JOIN order_values_report r ON o.order_id=r.order_id
            WHERE year(o.order_date)=1998 AND month(o.order_date) IN (4,5))
            SELECT cast(round(sum(v)) as bigint),
                cast(round(sum(v) FILTER(WHERE d<=n)) as bigint)
            FROM shortfalls CROSS JOIN last_day_number""",
    }


def verify():
    import duckdb
    from step4_readonly import _statement

    fetch()
    with duckdb.connect(config={"threads": 1, "enable_external_access": False}) as db:
        setup(db)
        names = {t for (t,) in db.execute("show tables").fetchall()}
        expected = truth()
        for sql in views().values():
            _statement(db, names, sql)
        for case, sql in replay().items():
            if db.execute(_statement(db, names, sql)).fetchall() != [expected[case]]:
                raise ValueError("Direct SQL disagrees with the source records")
        export, mail, above, cutoff, _ = _facts()
        rows = db.execute(
            """SELECT customer_id,order_id FROM order_values_report WHERE "Value Category"='Above Average'"""
        ).fetchall()
        if {o for _, o in rows} != above or {c for c, _ in rows} != export:
            raise ValueError("Order-level report disagreement")
        buyers = db.execute(
            "SELECT customer_id FROM account_overview WHERE value_category='Above Average'"
        ).fetchall()
        if {c for (c,) in buyers} != mail:
            raise ValueError("Account-level report disagreement")
        return {
            "export": len(export),
            "mailing": len(mail),
            "orders_above": len(above),
            "cutoff": str(cutoff),
            "truth": expected,
        }


if __name__ == "__main__":
    print(json.dumps(verify(), indent=2))
