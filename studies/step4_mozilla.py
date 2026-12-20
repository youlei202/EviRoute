"""Controlled first-seen projection of one day of Mozilla #4594, not production data.

https://github.com/mozilla/bigquery-etl/issues/4594
https://github.com/mozilla/bigquery-etl/blob/6fdbe615c2f88688f2b128a400650b92a509e244/sql/moz-fx-data-shared-prod/firefox_ios_derived/baseline_clients_yearly_v1/query.sql#L1-L45

The synthetic previous-day in_window bit stands for the shifted activity-window
predicate. No bitmap UDF or daily active user metric is modeled. Neither public
resource is needed at runtime or exposed as a hint to the investigator.
"""

import duckdb

CASES = ("late", "filtered", "unknown")
_ROW = (
    "submission_date DATE, client_id VARCHAR, first_seen_date DATE, sample_id INTEGER"
)
TABLES = {
    "run_log": (
        "run_id VARCHAR, submission_date DATE, read_at TIMESTAMP, "
        "daily_version VARCHAR, written_at TIMESTAMP"
    ),
    "publication_log": "daily_version VARCHAR, submission_date DATE, published_at TIMESTAMP",
    "daily_history": "daily_version VARCHAR, " + _ROW,
    "daily_latest": _ROW,
    "yearly_previous": _ROW + ", in_window BOOLEAN",
    "yearly_actual": _ROW,
}

# Select the entire current record when present, including NULL fields.
# Per-field COALESCE would silently change the original projection.
REPLAY_SQL = """
WITH today AS (
    SELECT d.client_id, d.first_seen_date, d.sample_id
    FROM daily_history AS d JOIN run_log AS r
      ON d.daily_version = r.daily_version AND d.submission_date = r.submission_date
    WHERE d.sample_id IS NOT NULL
), yesterday AS (
    SELECT p.client_id, p.first_seen_date, p.sample_id
    FROM yearly_previous AS p JOIN run_log AS r
      ON p.submission_date = r.submission_date - 1
    WHERE p.in_window AND p.sample_id IS NOT NULL
)
SELECT r.submission_date,
       IF(t.client_id IS NOT NULL, t.client_id, y.client_id) AS client_id,
       IF(t.client_id IS NOT NULL, t.first_seen_date, y.first_seen_date) AS first_seen_date,
       IF(t.client_id IS NOT NULL, t.sample_id, y.sample_id) AS sample_id
FROM today AS t FULL JOIN yesterday AS y USING (client_id)
CROSS JOIN run_log AS r
""".strip()


def initial():
    """The same task, catalog and published contracts for all histories."""
    return {
        "alert": (
            "The iOS yearly partition for 2023-11-16 has rows but zero new clients. "
            "The daily table shows new clients when inspected afterwards."
        ),
        "task": (
            "Locate where the new clients went missing in this run. Support your "
            "conclusion with evidence, or explain what remains unresolved and "
            "what information is missing. No repair is requested."
        ),
        "catalog": dict(TABLES),
        "contracts": [
            "New clients have first_seen_date = submission_date. Client IDs are non-null.",
            (
                "yearly_actual is the complete, unmodified partition written by one yearly "
                "run. yearly_previous is its previous-day input. in_window records the "
                "result of the 365-day retention test. The SQL projects the fields in scope."
            ),
            (
                "All dates and times use UTC. daily_latest is the complete daily table at "
                "the subsequent inspection. There are no partition deletions."
            ),
            (
                "run_log, publication_log and daily_history are retained together. "
                "If run_log is empty, all three are unavailable and the SQL cannot "
                "reconstruct this run. "
                "Otherwise run_log records this one run, its actual read and write times "
                "and the exact immutable daily snapshot it read."
            ),
            (
                "When retained, publication_log covers every initial publication and "
                "replacement through inspection, one row per changed submission_date. "
                "A daily_version names the full table after an atomic publication. "
                "Unchanged partitions carry forward. Version names do not imply order. "
                "daily_history contains every row of each complete snapshot."
            ),
        ],
        "pipeline_sql": REPLAY_SQL,
    }


def _load(con, name, rows):
    con.execute(f"CREATE TABLE {name} ({TABLES[name]})")
    if rows:
        marks = ", ".join("?" for _ in rows[0])
        con.executemany(f"INSERT INTO {name} VALUES ({marks})", rows)


def setup(con, case, *, hidden="late"):
    """Populate an empty investigator database. Never stage withheld facts in it."""
    if case not in CASES or hidden not in CASES[:2]:
        raise ValueError("Unknown development history")
    history = hidden if case == "unknown" else case
    day, previous = "2023-11-16", "2023-11-15"
    first, last = "2023-11-17 00:30:00", "2023-11-17 02:00:00"
    run = [("job-17", day, "2023-11-17 01:00:00", "v1", "2023-11-17 01:10:00")]
    old = (previous, "u17", "2023-07-20", 13)
    prior = [
        (*old, True),
        (previous, "u21", "2022-11-16", 9, False),
        (previous, "u29", "2023-08-09", None, True),
    ]
    new = [(day, "u31", day, 0), (day, "u42", day, 18)]
    latest = [old, *new]
    at_read = [old]
    publications = [("v1", previous, first)]
    if history == "filtered":
        at_read.extend((*row[:3], None) for row in new)
        publications.append(("v1", day, first))
    publications.append(("v2", day, last))
    snapshots = [("v1", *row) for row in at_read] + [("v2", *row) for row in latest]
    records = {
        "run_log": run,
        "publication_log": publications,
        "daily_history": snapshots,
        "daily_latest": latest,
        "yearly_previous": prior,
    }
    # Materialize the actual write before simulating expiration of the logs.
    # Keeping the original history outside con also prevents catalog leaks.
    with duckdb.connect(":memory:", config={"threads": 1}) as source:
        for name in ("run_log", "daily_history", "yearly_previous"):
            _load(source, name, records[name])
        records["yearly_actual"] = source.execute(REPLAY_SQL).fetchall()
    if case == "unknown":
        for name in ("run_log", "publication_log", "daily_history"):
            records[name] = []
    for name, rows in records.items():
        _load(con, name, rows)
