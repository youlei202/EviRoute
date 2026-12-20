"""One isolated, single-threaded DuckDB per investigation.

The trusted setup callback builds only the tables the investigator may see.
All reads, including log reads, use query(). The caller owns the session budget.
This is a restricted development interface, not a sandbox for untrusted code.
"""

import json
from threading import Timer
from time import monotonic

import duckdb
import sqlglot
from sqlglot import exp


def _words(text):
    return frozenset(text.split())


# Positive lists at two levels. SQLGlot limits the accepted SQL fragment.
# DuckDB checks the functions and physical relations it will actually bind.
_NODES = _words(
    """
    select from table tablealias alias column identifier star with cte subquery
    union intersect except distinct join where group having order ordered limit
    offset filter qualify window windowspec partition exists
    literal null boolean paren case if coalesce nullif cast trycast datatype
    datatypeparam and or not is in eq neq gt gte lt lte nullsafeeq nullsafeneq
    between like ilike neg add sub mul div mod intdiv
    count countif max min avg sum logicaland logicalor anyvalue first last
    rownumber rank denserank lead lag firstvalue lastvalue
    round floor ceil abs greatest least lower upper length substring trim
    date datediff dateadd datesub datetrunc timestamptrunc timestampdiff
    timetostr extract year month day dayofmonth hour minute second interval var
    anonymous
"""
)
_FUNCTIONS = _words(
    """
    + - * / // % ~~ ~~* !~~ !~~* count count_star count_if countif max min
    avg sum bool_and bool_or any_value first last row_number rank dense_rank
    lead lag first_value last_value round floor ceil ceiling abs greatest least
    lower upper length substring substr trim ltrim rtrim nullif coalesce
    date_diff datediff date_add date_sub date_trunc datetrunc date_part
    datepart strftime year month day dayofmonth hour minute second trunc
    to_years to_months to_days to_hours to_minutes to_seconds
"""
)
_SPECIAL = _words(
    """
    current_catalog current_date current_role current_schema current_time
    current_timestamp current_user localtime localtimestamp session_user user
"""
)


def encode(result):
    """Use the same representation for token counting and model input."""
    return json.dumps(
        result, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


class _Rejected(Exception):
    """Only fixed, caller-safe labels should be used here."""


def _nodes(obj, tables):
    if isinstance(obj, list):
        for child in obj:
            yield from _nodes(child, tables)
    elif isinstance(obj, dict):
        # DuckDB's get_table_names binds empty tables, breaking JOIN USING.
        # Check each CTE before adding it to its enclosing query's scope.
        for cte in obj.get("cte_map", {}).get("map", []):
            yield from _nodes(cte["value"], tables)
            tables = tables | {cte["key"].lower()}
        if obj.get("type") == "BASE_TABLE" and obj["table_name"].lower() not in tables:
            raise _Rejected("unknown table")
        yield obj
        for key, child in obj.items():
            if key != "cte_map":
                yield from _nodes(child, tables)


def _statement(con, tables, sql):
    if not isinstance(sql, str) or not sql.strip() or len(sql) > 16_384 or "\0" in sql:
        raise _Rejected("expected SQL of 1 to 16384 characters")
    stmts = con.extract_statements(sql)
    if len(stmts) != 1 or stmts[0].type != duckdb.StatementType.SELECT:
        raise _Rejected("expected one SELECT statement")
    tree = sqlglot.parse_one(sql, dialect="duckdb")
    if not isinstance(tree, exp.Query) or any(n.key not in _NODES for n in tree.walk()):
        raise _Rejected("unsupported SQL expression")
    if any(n.args.get("recursive") for n in tree.find_all(exp.With)):
        raise _Rejected("recursive queries are disabled")

    # Parse only, against a bound string. Do not run a rewritten query.
    ast = json.loads(
        con.execute(
            "SELECT json_serialize_sql(?, skip_empty := true, skip_null := true)", [sql]
        ).fetchone()[0]
    )
    if ast["error"] or len(ast["statements"]) != 1:
        raise _Rejected("unsupported SELECT")
    for node in _nodes(ast, tables):
        if node.get("type") in ("TABLE_FUNCTION", "RECURSIVE_CTE_NODE"):
            raise _Rejected("table functions and recursion are disabled")
        if node.get("schema_name") or node.get("catalog_name"):
            raise _Rejected("use unqualified table names")
        if "function_name" in node and node["function_name"].lower() not in _FUNCTIONS:
            raise _Rejected("unsupported function")
        names = node.get("column_names", [])
        if len(names) == 1 and names[0].lower() in _SPECIAL:
            raise _Rejected("ambient values are disabled")
    return stmts[0]


class ReadOnly:
    def __init__(self, setup, count_tokens, *, timeout=5.0):
        self._setup = setup
        self._count = count_tokens
        self._timeout = timeout
        self.costs = []

    def __enter__(self):
        self._con = duckdb.connect(
            ":memory:",
            config={
                "threads": 1,
                "memory_limit": "256MB",
                "max_temp_directory_size": "0B",
                "python_enable_replacements": False,
                "enable_external_access": False,
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
            },
        )
        try:
            self._setup(self._con)
            self._tables = {
                r[0].lower() for r in self._con.execute("SHOW TABLES").fetchall()
            }
            self._con.execute("SET max_expression_depth = 100")
            self._con.execute("SET lock_configuration = true")
            return self
        except Exception:
            self._con.close()
            raise

    def __exit__(self, *_):
        self._con.close()

    def _fetch(self, stmt, cost):
        # DuckDB interrupts are cooperative. Join the timer before the next read.
        con = self._con
        timer = Timer(self._timeout, con.interrupt)
        con.execute("BEGIN TRANSACTION READ ONLY")
        timer.start()
        start = monotonic()
        try:
            cur = con.execute(stmt)
            return [c[0] for c in cur.description], cur.fetchmany(101)
        finally:
            cost["sql_ms"] = (monotonic() - start) * 1000
            timer.cancel()
            timer.join()
            con.rollback()

    def replay_scans(self, sql):
        """Offline evaluator only. Revalidate the query before profiling it.

        Scan counts are physical-plan counters, not storage bytes or timings.
        No EXPLAIN tool is offered to the model.
        """
        _statement(self._con, self._tables, sql)
        (profile,) = self._con.extract_statements(
            "EXPLAIN (ANALYZE, FORMAT JSON) " + sql
        )
        plan = json.loads(self._fetch(profile, {})[1][0][1])
        scans = []
        stack = [plan]
        while stack:
            node = stack.pop()
            if node.get("operator_type") == "TABLE_SCAN":
                scans.append(
                    {
                        "table": node["extra_info"].get("Table"),
                        "rows": node.get("operator_rows_scanned"),
                    }
                )
            stack.extend(node.get("children", []))
        return scans

    def _clip(self, columns, rows):
        # Preserve exact decimal values as strings, as well as dates and times.
        data = json.loads(json.dumps(rows[:100], default=str, allow_nan=False))

        def prefix(n):
            return {
                "ok": True,
                "columns": columns,
                "rows": data[:n],
                "truncated": n < len(rows),
            }

        result = prefix(len(data))
        if self._count(encode(result)) <= 2048:
            return result
        lo, hi = 0, len(data)
        if self._count(encode(prefix(0))) > 2048:
            return {
                "ok": False,
                "error": "column names exceed token budget",
                "truncated": True,
            }
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if self._count(encode(prefix(mid))) <= 2048:
                lo = mid
            else:
                hi = mid
        return prefix(lo)

    def query(self, sql):
        start = monotonic()
        cost = {"sql_ms": None, "rows_scanned": None, "bytes_read": None}
        try:
            stmt = _statement(self._con, self._tables, sql)
            result = self._clip(*self._fetch(stmt, cost))
        except _Rejected as exc:
            result = {"ok": False, "error": str(exc)}
        except (sqlglot.errors.SqlglotError, duckdb.ParserException, RecursionError):
            result = {"ok": False, "error": "invalid or unsupported SELECT syntax"}
        except duckdb.InterruptException:
            result = {"ok": False, "error": "query timed out"}
        except duckdb.BinderException:
            result = {"ok": False, "error": "check columns and function arguments"}
        except (duckdb.Error, ValueError, OverflowError):
            result = {"ok": False, "error": "query or value conversion failed"}
        cost.update(
            elapsed_ms=(monotonic() - start) * 1000,
            rows_returned=len(result.get("rows", [])),
            ok=result["ok"],
            truncated=result.get("truncated", False),
        )
        self.costs.append(cost)
        return result
