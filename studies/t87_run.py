"""T8.7 development-only transport for frozen EviRoute, with no automatic retries."""

import argparse
import json
import os
from threading import Lock
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import product
from pathlib import Path
from urllib.request import Request, urlopen

import t85_freeze
from pairing_preflight import ARMS
from step4_readonly import encode
from t6_freeze_access import require
from t73_catalog import ROOT, emit
from t83_audit import CACHE, PROFILES_83, TASKS
from t83_client import _ENDPOINTS
from t83_dev import counters, trial
from t85_check import version_trial
from t85_layers import investigate

OUT = ROOT / "results/studies/t87"
LOCK = "3f901de6e0d6e97184ef9ba05a84c9efb1f9967222c10610e199ad0c2c002c52"
SEED = {
    "views": 11,
    "proposal": 11,
    "full": 11,
    "unchanged": 11,
    "single": 23,
    "double": 47,
}


def fixture(arm, counts, name):
    if name in TASKS:
        return trial(arm, counts, **TASKS[name])
    require(name in SEED, "unknown fixture")
    return version_trial(arm, counts, name, full=(name == "single"))


def preflight(counts):
    frozen = t85_freeze.canonical()
    require(
        frozen == t85_freeze.LOCK.read_bytes() and sha256(frozen).hexdigest() == LOCK,
        "wrong frozen method",
    )
    grid = {}
    for name, seed in SEED.items():
        hashes = set()
        for arm in ARMS:
            with fixture(arm, counts, name) as t:
                hashes.add(sha256(encode(t.public).encode()).hexdigest())
        require(len(hashes) == 1, "unequal public materials")
        grid[name] = {"packet": hashes.pop(), "seed": seed}
    return {
        "method_sha256": LOCK,
        "profiles": PROFILES_83,
        "arms": ARMS,
        "inputs": grid,
        "positions": len(grid) * len(ARMS) * len(PROFILES_83),
        "formal": False,
    }


def live(profile, counts, output):
    require(
        json.loads(encode(preflight(counts)))
        == json.loads((OUT / "inputs.json").read_text()),
        "preflight drift",
    )
    model, port = _ENDPOINTS[profile]
    req = Request(
        f"http://127.0.0.1:{port}/v1/models",
        headers={"Authorization": "Bearer " + os.environ["EVIROUTE_API_KEY"]},
    )
    with urlopen(req, timeout=15) as res:
        served = json.load(res)["data"]
    require(
        len(served) == 1
        and served[0]["id"] == model
        and served[0]["max_model_len"] == 65536,
        "unexpected model",
    )
    root = output / profile
    root.mkdir(parents=True, exist_ok=False)

    def run_slot(slot):
        name, arm = slot
        path = root / f"{name}-{arm}.json"
        print("start", profile, name, arm, flush=True)
        with fixture(arm, counts, name) as base:
            row = investigate(base, profile, SEED[name])
        with path.open("x") as stream:
            stream.write(encode(row) + "\n")
        print("finish", profile, name, arm, row["stop"], flush=True)
        require(row["stop"] != "service_failure", "service interrupted")

    slots = iter(product(SEED, ARMS))
    lock = Lock()

    def worker():
        while True:
            with lock:
                slot = next(slots, None)
            if slot is None:
                return
            run_slot(slot)

    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(worker) for _ in range(2)]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", choices=PROFILES_83)
    parser.add_argument("--tokenizers", type=Path, default=CACHE)
    parser.add_argument("--output", type=Path, default=OUT / "trials")
    args = parser.parse_args()
    counts = counters(args.tokenizers)
    if args.live:
        live(args.live, counts, args.output)
    else:
        emit(preflight(counts))
