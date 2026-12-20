"""T7.3. Verify two public source snapshots. Print metadata only. --fetch requires gh."""

import argparse
import csv
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha1, sha256
from io import StringIO
from pathlib import Path

CACHE = Path(__file__).resolve().parents[1] / "local" / "t73-data" / "open"
PINS = {
    "tavitatavi/horizon-funding-data-warehouse": {
        "commit": "b898700402d27daca03d23ca365bdd7c0a2b209e",
        "tree": "1b334afb77cc749855b3c1820c6815c5a348e7df",
        "models": "models",
        "model_tree": "96476caa06853d0b12306be2a6f76c9872fbef55",
        "index_sha256": "7c06407278eb32765ab4d33560a74a070c220ee2fe8e8af481e7b7b92a5c85f9",
        "csv": {
            "data/raw/organization.csv": (
                "6411bab2be8b11f0ec1b2f79e8055ffa30ac55dd",
                55642065,
            ),
            "data/raw/project.csv": (
                "d8113759bc52f21cc70e4145bb861177d3cf9fe8",
                51840133,
            ),
        },
    },
    "iChocko/panel-obra-publica-mx": {
        "commit": "30c0d1f64212bd20e8cca6d7ed16b5ed463ae47d",
        "tree": "a2b974afe0484b6c79c692dae4139404aab892b2",
        "models": "dbt/models",
        "model_tree": "3d15154741c9fc5b521a37b2c7ee7e484ebd4565",
        "index_sha256": "ee0d0309ed0300ab535c5b4732ad6a25b281f062883a487f136af38fdd640009",
        "csv": {
            "data/muestras/opa_2015_anual_antigua_vivo.csv": (
                "8bfbce30db43f745cc2169454b5e1aa7b8e9b45c",
                3701756,
            ),
            "data/muestras/opa_2019_anual_intermedia_vivo.csv": (
                "a7e549803e385e8fad632ccc1f54bfc44e3856ab",
                2677602,
            ),
            "data/muestras/opa_2021_anual_reciente_vivo.csv": (
                "5e207eba3eae870750bdba1e0733b2bcd57f58fc",
                1963042,
            ),
        },
    },
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def api(repo, path, raw=False):
    args = ["gh", "api", f"repos/{repo}/git/{path}"]
    if raw:
        args += ["-H", "Accept: application/vnd.github.raw+json"]
    for _ in range(3):
        try:
            body = subprocess.run(
                args, capture_output=True, check=True, timeout=240
            ).stdout
            return body if raw else json.loads(body)
        except (subprocess.SubprocessError, json.JSONDecodeError):
            continue
    raise RuntimeError("GitHub retrieval failed for " + repo + " " + path)


def check_blob(body, oid, length):
    require(len(body) == length, "byte count changed: " + oid)
    require(
        sha1(f"blob {length}\0".encode() + body).hexdigest() == oid,
        "object changed: " + oid,
    )


def obtain(job):
    repo, oid, length = job
    path = CACHE / oid
    if not path.exists():
        body = api(repo, "blobs/" + oid, raw=True)
        check_blob(body, oid, length)
        path.write_bytes(body)


def fetch_metadata(repo, pin):
    commit = api(repo, "commits/" + pin["commit"])
    require(
        commit["sha"] == pin["commit"] and commit["tree"]["sha"] == pin["tree"],
        "wrong commit",
    )
    tree = api(repo, "trees/" + pin["tree"] + "?recursive=1")
    require(tree["sha"] == pin["tree"] and not tree["truncated"], "incomplete tree")
    index = {e["path"]: e for e in tree["tree"]}
    require(index[pin["models"]]["sha"] == pin["model_tree"], "model tree changed")
    data_dir = Path(next(iter(pin["csv"]))).parent
    require(
        {p for p in index if Path(p).parent == data_dir and p.endswith(".csv")}
        == set(pin["csv"]),
        "CSV inventory differs",
    )
    for name, (oid, length) in pin["csv"].items():
        require(
            (index[name]["sha"], index[name]["size"]) == (oid, length), "wrong CSV pin"
        )
    files = {
        p: e["sha"]
        for p, e in index.items()
        if p.startswith(pin["models"] + "/")
        and e["type"] == "blob"
        and p.endswith((".sql", ".yml", ".yaml"))
        and not any(
            s in p.lower() for s in ("test", "task", "answer", "fixture", "solution")
        )
    }
    (CACHE / (pin["commit"] + ".json")).write_text(json.dumps(files, sort_keys=True))


def read_csv(body, *, strict=True):
    for codec in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            decoded = body.decode(codec)
            break
        except UnicodeDecodeError:
            continue
    counts = {"decoder": codec, "status": "unparsed"}
    first = decoded.partition("\n")[0]
    sep = max(",;\t|", key=first.count)
    if not first.count(sep):
        return counts
    reader = csv.reader(StringIO(decoded, newline=""), delimiter=sep, strict=strict)
    n = blank = bad = 0
    try:
        width = len(next(reader, []))
        counts.update(delimiter=sep, width=width)
        for row in reader:
            if not row:
                blank += 1
                continue
            n += 1
            bad += len(row) != width
    except csv.Error:
        counts.update(status="parse_failure", records_before_error=n)
        if strict:
            counts["permissive"] = read_csv(body, strict=False)
        return counts
    counts.update(
        records_excluding_header=n,
        wrong_width=bad,
        blank=blank,
        status="rectangular" if n and not bad and width > 1 else "review",
    )
    return counts


def audit(pin):
    files = json.loads((CACHE / (pin["commit"] + ".json")).read_text())
    model_paths = [p for p in files if p.endswith(".sql")]
    inventory = {
        "sql_files": len(model_paths),
        "yaml_files": len(files) - len(model_paths),
        "path_blob_sha256": sha256(
            json.dumps(sorted(files.items())).encode()
        ).hexdigest(),
    }
    require(
        inventory["path_blob_sha256"] == pin["index_sha256"], "model index mismatch"
    )
    data = {}
    for path, (oid, length) in pin["csv"].items():
        body = (CACHE / oid).read_bytes()
        check_blob(body, oid, length)
        data[path] = dict(
            blob=oid, bytes=length, sha256=sha256(body).hexdigest(), **read_csv(body)
        )
    return {
        **{k: v for k, v in pin.items() if k != "index_sha256"},
        "csv": data,
        "inventory": inventory,
        "scope": "source files and model directory only",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="check remote pins and obtain missing inputs",
    )
    args = parser.parse_args()
    if args.fetch:
        CACHE.mkdir(parents=True, exist_ok=True)
        jobs = []
        for repo, pin in PINS.items():
            fetch_metadata(repo, pin)
            jobs.extend((repo, oid, size) for oid, size in pin["csv"].values())
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(obtain, jobs))
    csv.field_size_limit(16 * 1024 * 1024)
    result = {repo: audit(pin) for repo, pin in PINS.items()}
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
