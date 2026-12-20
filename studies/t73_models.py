"""Acquire only SQL and YAML under the pinned model subtrees, by blob id."""

import argparse
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha1, sha256

from t73_catalog import ADE, BASE, CACHE, api, emit, require

DIRECTORY = CACHE / "models"


def load_blob(oid):
    require(len(oid) == 40 and int(oid, 16) >= 0, "invalid object id")
    content = (DIRECTORY / oid).read_bytes()
    require(
        sha1(f"blob {len(content)}\0".encode() + content).hexdigest() == oid,
        "source blob mismatch",
    )
    return content


def obtain(src):
    repo, oid = src
    local = DIRECTORY / oid
    if not local.exists():
        for attempt in range(3):
            response = subprocess.run(
                [
                    "gh",
                    "api",
                    f"repos/{repo}/git/blobs/{oid}",
                    "-H",
                    "Accept: application/vnd.github.raw+json",
                ],
                capture_output=True,
                check=False,
                timeout=90,
            )
            if response.returncode == 0:
                break
        response.check_returncode()
        require(
            sha1(
                f"blob {len(response.stdout)}\0".encode() + response.stdout
            ).hexdigest()
            == oid,
            "source changed",
        )
        local.write_bytes(response.stdout)
    load_blob(oid)


def collect():
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    probe = json.loads((BASE / "probe.json").read_text())["sources"]
    catalog = json.loads((BASE / "catalog.json").read_text())
    result = {}
    sources = set()
    for repo, meta in catalog.items():
        tree = api(repo, "git/trees/" + meta["tree"] + "?recursive=1")
        require(
            tree["sha"] == meta["tree"] and not tree["truncated"], "tree pin changed"
        )
        for name, project in meta["projects"].items():
            if not probe[repo]["entries"][name]["candidate"]:
                continue
            prefix = (name + "/" if repo == ADE else "") + "models/"
            files = {
                x["path"][len(prefix) :]: x["sha"]
                for x in tree["tree"]
                if x["type"] == "blob" and x["path"].startswith(prefix)
            }
            digest = sha256(
                json.dumps(
                    sorted(("models/" + k, v) for k, v in files.items())
                ).encode()
            ).hexdigest()
            require(digest == project["models_digest"], "wrong model directory")
            # Do not retrieve tests, tasks, documentation, macros, or executable scripts.
            files = {
                k: v for k, v in files.items() if k.endswith((".sql", ".yml", ".yaml"))
            }
            sources.update((repo, v) for v in files.values())
            result[name] = files
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(obtain, sorted(sources)))
    return result


def index():
    return json.loads((DIRECTORY / "index.json").read_text())


def summary(data):
    out = {}
    for project, files in data.items():
        for oid in files.values():
            load_blob(oid)
        out[project] = {
            "files": len(files),
            "sql": sum(k.endswith(".sql") for k in files),
            "index_sha256": sha256(
                json.dumps(files, sort_keys=True).encode()
            ).hexdigest(),
        }
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    if parser.parse_args().fetch:
        result = collect()
        (DIRECTORY / "index.json").write_text(json.dumps(result, sort_keys=True))
    emit(summary(index()))
