"""Additional checks after the first metadata preflight. No task access."""

import csv
import io
import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path

import duckdb
import sqlglot
from t73_catalog import BASE, CACHE, emit, require, valid
from t73_models import index, load_blob, summary
from t73_open import CACHE as CSV_CACHE
from t73_open import PINS, check_blob
from t73_replay import NAME, Skip, declarations, quote, render, trial


def resolve(db, name, tables):
    matches = [pair for pair in tables if pair[1].lower() == name.lower()]
    if len(matches) != 1:
        raise Skip("no_unique_published_input")
    relation = ".".join(map(quote, matches[0]))
    db.execute(
        f"CREATE OR REPLACE TEMP VIEW {quote('t73_' + name)} AS SELECT * FROM {relation}"
    )


def bounded(db, files, on_replay=None):
    tables = set(
        db.execute(
            "SELECT schema_name, table_name FROM duckdb_tables() WHERE NOT internal AND NOT temporary"
        ).fetchall()
    )
    sources, _ = declarations(files)
    names = Counter(Path(p).stem for p in files if p.endswith(".sql"))
    reasons = Counter()
    matched = []
    structured = 0
    for path, oid in sorted(files.items()):
        if not path.endswith(".sql"):
            continue
        name = Path(path).stem
        try:
            if names[name] != 1 or not re.fullmatch(NAME, name):
                raise Skip("ambiguous_name")
            if sum(t[1].lower() == name.lower() for t in tables) != 1:
                raise Skip("no_unique_published_output")
            text, deps, operations = render(load_blob(oid).decode(), sources, tables)
            if not deps or name.lower() in {d.lower() for d in deps}:
                raise Skip("unbound_or_self")
            # Keep every input on the pinned published snapshot.
            for dep in sorted(deps):
                resolve(db, dep, tables)
            db.execute("DROP VIEW IF EXISTS temp." + quote("t73_" + name))
            rows, status = trial(db, name, text, tables)
            if rows and status == "equal_bag" and on_replay is not None:
                on_replay(db, name, text, "boundary", status)
            db.execute("DROP TABLE temp." + quote("t73_" + name))
            reasons[status] += 1
            if status == "equal_bag" and rows:
                matched.append(oid)
                structured += int(operations)
        except Skip as error:
            reasons[str(error)] += 1
        except (UnicodeError, sqlglot.errors.SqlglotError):
            reasons["parse_error"] += 1
        except duckdb.Error as error:
            reasons[type(error).__name__] += 1
    require(sum(reasons.values()) == sum(names.values()), "missing model")
    return {
        "outcomes": dict(reasons),
        "nonempty_equal": len(matched),
        "nonempty_equal_join_filter_union": structured,
        "matched_sha256": sha256(json.dumps(sorted(matched)).encode()).hexdigest(),
    }


def escaped_csv():
    outputs = {}
    csv.field_size_limit(16 * 1024 * 1024)
    pin = PINS["tavitatavi/horizon-funding-data-warehouse"]
    for name, (oid, length) in pin["csv"].items():
        local = CSV_CACHE / oid
        body = local.read_bytes()
        check_blob(body, oid, length)
        n = bad = 0
        rows = csv.reader(
            io.StringIO(body.decode("utf-8-sig"), newline=""),
            delimiter=";",
            strict=True,
            escapechar=chr(92),
            doublequote=False,
        )
        width = len(next(rows))
        first = sha256()
        for row in rows:
            n += 1
            bad += int(len(row) != width)
            first.update(json.dumps(row, ensure_ascii=False).encode() + b"\n")
        count = 0
        second = sha256()
        try:
            with duckdb.connect(config={"threads": 1}) as db:
                cursor = db.execute(
                    """SELECT * FROM read_csv(?, delim=';', header=true, all_varchar=true,
                                   nullstr='__T73_NO_NULL__', strict_mode=true, parallel=false, quote='"', escape='\\')""",
                    [str(local)],
                )
                while block := cursor.fetchmany(4096):
                    for record in block:
                        count += 1
                        second.update(
                            json.dumps(record, ensure_ascii=False).encode() + b"\n"
                        )
            status = (
                "agreed"
                if not bad and count == n and first.digest() == second.digest()
                else "disagree"
            )
        except duckdb.Error as error:
            status = type(error).__name__
        outputs[name] = {
            "backslash_quotes": body.count(bytes((92, 34))),
            "python_wrong_width": bad,
            "python_records": n,
            "agreement_or_duckdb_error": status,
        }
    return outputs


def report(on_replay=None):
    require(
        duckdb.__version__ == "1.4.3" and sqlglot.__version__ == "30.40.0",
        "version mismatch",
    )
    data = index()
    require(
        summary(data) == json.loads((BASE / "models.json").read_text()),
        "model content changed",
    )
    meta = json.loads((BASE / "catalog.json").read_text())
    pins = {k: v for src in meta.values() for k, v in src["databases"].items()}
    results = {}
    for project, files in sorted(data.items()):
        path = CACHE / (project + ".duckdb")
        require(valid(path, pins[project]), "snapshot mismatch")
        config = {
            "threads": 1,
            "memory_limit": "2GB",
            "max_temp_directory_size": "0B",
            "enable_external_access": "false",
            "autoload_known_extensions": "false",
            "autoinstall_known_extensions": "false",
            "allow_community_extensions": "false",
        }
        with duckdb.connect(str(path), read_only=True, config=config) as db:
            results[project] = bounded(
                db, files, on_replay(project) if on_replay else None
            )
    return {"published_boundary": results, "additional_csv_dialect": escaped_csv()}


if __name__ == "__main__":
    emit(report())
