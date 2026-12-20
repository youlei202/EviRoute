"""Pin public base project metadata, never a benchmark task or an answer."""

import argparse
import json
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "results/studies/t73"
CACHE = ROOT / "local/t73-data"
ADE = "dbt-labs/ade-bench"
PUBLIC = "Ddscully/dlt-dbt-duckdb-evidence"
PROJECTS = {
    ADE: (
        "c305600ebf17e7e7c4550bd401b6ddb530beb7c8",
        "shared/projects/dbt",
        "databases",
    ),
    PUBLIC: ("fc34d3bd4fed44fc1ec3491ef6c086847bc18471", "dbt", "data-2026-12-02"),
}


def require(condition, why):
    if not condition:
        raise ValueError(why)


def emit(data):
    print(
        json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
    )


def api(repo, url):
    return json.loads(
        subprocess.check_output(
            ["gh", "api", f"repos/{repo}/{url}".rstrip("/")], timeout=120
        )
    )


def stats(files):
    paths = [p for p in files if p.startswith("models/")]
    sql = [files[p] for p in paths if p.endswith(".sql")]
    return {
        "dbt_project": "dbt_project.yml" in files,
        "model_sql_files": len(sql),
        "unique_sql_blobs": len(set(sql)),
        "model_yaml_files": sum(p.endswith((".yml", ".yaml")) for p in paths),
        "models_digest": sha256(
            json.dumps(sorted((p, files[p]) for p in paths)).encode()
        ).hexdigest(),
    }


def catalog(repo):
    commit, path, tag = PROJECTS[repo]
    parent, name = path.rsplit("/", 1) if "/" in path else ("", path)
    listing = api(repo, f"contents/{parent}".rstrip("/") + f"?ref={commit}")
    tree = next(x["sha"] for x in listing if x["name"] == name and x["type"] == "dir")
    data = api(repo, f"git/trees/{tree}?recursive=1")
    require(data["sha"] == tree and not data["truncated"], "incomplete source tree")
    blobs = {x["path"]: x["sha"] for x in data["tree"] if x["type"] == "blob"}
    if repo == ADE:
        projects = {
            x["path"]: {
                "tree": x["sha"],
                **stats(
                    {
                        k.split("/", 1)[1]: v
                        for k, v in blobs.items()
                        if k.startswith(x["path"] + "/")
                    }
                ),
            }
            for x in data["tree"]
            if x["type"] == "tree" and "/" not in x["path"]
        }
    else:
        projects = {"warehouse": {"tree": tree, **stats(blobs)}}
    release = api(repo, f"releases/tags/{tag}")
    require(release["tag_name"] == tag, "release tag")
    if repo == PUBLIC:
        require(api(repo, "commits/" + tag)["sha"] == commit, "release source changed")
    assets = {}
    for obj in release["assets"]:
        filename = obj["name"]
        if not filename.endswith(".duckdb"):
            continue
        require(
            Path(filename).name == filename and obj["digest"].startswith("sha256:"),
            "invalid asset",
        )
        assets[filename[:-7]] = {
            "sha256": obj["digest"][7:],
            "bytes": obj["size"],
            "id": obj["id"],
        }
    return {
        "commit": commit,
        "path": path,
        "tree": tree,
        "tag": tag,
        "release_id": release["id"],
        "repository_license": api(repo, "")["license"]["spdx_id"],
        "projects": projects,
        "databases": assets,
    }


def file_digest(path):
    h = sha256()
    with path.open("rb") as f:
        for part in iter(lambda: f.read(1 << 20), b""):
            h.update(part)
    return h.hexdigest()


def valid(path, entry):
    return (
        path.is_file()
        and path.stat().st_size == entry["bytes"]
        and file_digest(path) == entry["sha256"]
    )


def inspect_file(repo, name, entry, fetch):
    filename = name + ".duckdb"
    require(
        Path(filename).name == filename and name.replace("_", "").isalnum(),
        "unsafe asset name",
    )
    local = CACHE / filename
    if not local.exists() and fetch:
        CACHE.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=CACHE) as directory:
            remote = [
                "gh",
                "release",
                "download",
                PROJECTS[repo][2],
                "--repo",
                repo,
                "--pattern",
                filename,
                "--dir",
                directory,
            ]
            subprocess.run(remote, check=True, timeout=1800)
            path = Path(directory) / filename
            require(valid(path, entry), f"{filename} differs from release pin")
            with path.open("rb") as f, local.open("xb") as out:
                for part in iter(lambda: f.read(1 << 20), b""):
                    out.write(part)
    require(valid(local, entry), f"missing or invalid asset {filename}")
    config = {
        "enable_external_access": "false",
        "threads": 1,
        "autoload_known_extensions": "false",
        "autoinstall_known_extensions": "false",
    }
    try:
        with duckdb.connect(str(local), read_only=True, config=config) as db:
            pairs = db.execute("""SELECT schema_name,table_name FROM duckdb_tables()
                                WHERE NOT internal AND NOT temporary ORDER BY 1,2""").fetchall()
            counts = []
            for pair in pairs:
                quoted = ".".join('"' + x.replace('"', '""') + '"' for x in pair)
                counts.append(
                    db.execute(f"SELECT count(*) FROM {quoted}").fetchone()[0]
                )
            return {
                "verified_bytes": entry["bytes"],
                "tables": len(counts),
                "nonempty": sum(x > 0 for x in counts),
                "physical_rows": sum(counts),
                "opened": True,
            }
    except duckdb.Error as error:
        return {
            "verified_bytes": entry["bytes"],
            "opened": False,
            "error_class": type(error).__name__,
        }


def probe(metadata, fetch):
    require(duckdb.__version__ == "1.4.3", "use DuckDB 1.4.3")
    result = {}
    require(set(metadata) == set(PROJECTS), "project list")
    for repo, m in metadata.items():
        require((m["commit"], m["path"], m["tag"]) == PROJECTS[repo], "source pin")
        files = m["databases"]
        require(
            len({v["sha256"] for v in files.values()}) == len(files), "duplicate DB"
        )
        out = {}
        for name in sorted(files.keys() | m["projects"].keys()):
            p = m["projects"].get(name, {})
            record = (
                inspect_file(repo, name, files[name], fetch) if name in files else {}
            )
            record["model_sql_files"] = p.get("model_sql_files", 0)
            record["candidate"] = bool(
                p.get("dbt_project")
                and record["model_sql_files"]
                and record.get("nonempty")
            )
            out[name] = record
        result[repo] = {
            "assets": len(files),
            "projects": len(m["projects"]),
            "entries": out,
            "candidates": sum(x["candidate"] for x in out.values()),
        }
    return {
        "duckdb": duckdb.__version__,
        "sources": result,
        "catalog_sha256": file_digest(BASE / "catalog.json"),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--live",
        action="store_true",
        help="query GitHub metadata and print the catalog",
    )
    action.add_argument(
        "--fetch",
        action="store_true",
        help="fetch missing public databases by pinned release tag",
    )
    args = parser.parse_args()
    if args.live:
        emit({repo: catalog(repo) for repo in PROJECTS})
    else:
        emit(probe(json.loads((BASE / "catalog.json").read_text()), args.fetch))
