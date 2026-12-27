"""Shared readers for E11B's immutable artifacts. Keep gold out of the decision path."""
import hashlib
import gzip
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "repair_e11b"
PANELS = ("same185", "extra87", "bird")
MODELS = ("8B", "32B")
ARMS = ("masked", "joint", "profile")


def root(panel):
    return BASE if panel == "bird" else BASE / panel


def directory(work, panel):
    return work if panel == "bird" else work / panel


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def read(path):
    with (gzip.open(path, 'rt') if path.suffix == '.gz' else path.open()) as f:
        yield from map(json.loads, f)


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = ''.join(json.dumps(x, ensure_ascii=False, separators=(',', ':'))+'\n' for x in rows)
    payload = data.encode()
    path.write_bytes(gzip.compress(payload, mtime=0) if path.suffix == '.gz' else payload)


def frozen(panel, model):
    # Only expose prefix information the incumbent actually bought.
    raw = {}
    paid = {}
    for r in read(root(panel) / 'results' / f'live_{model}.jsonl.gz'):
        i = r['id']
        if r['arm'] == 'raw':
            raw[i] = r['queries']
        if r['arm'] != 'new':
            continue
        count = r['decisions']['FEQ']['paid']
        prefix = []
        incumbent = None
        for sql, obs in zip(dict.fromkeys(r['queries']), r['observed'], strict=True):
            result = {k: obs[k] for k in ('rows', 'cols', 'failure', 'ticks')}
            prefix.append(dict(sql=sql, **result))
            if obs['failure'] is None:
                incumbent = obs['label']
                break
        assert count == len(prefix) + int(bool(r['probe']))
        paid[i] = dict(prefix=prefix, paid=count, incumbent=incumbent,
                       prior_probe=int(bool(r['probe'])))
    assert raw.keys() == paid.keys()
    return {i: dict(raw=raw[i], **v) for i, v in paid.items()}


def load_bench(panel):
    os.environ['E11B_PANEL'] = panel
    sys.path.insert(0, str(BASE))
    # bench.py imports E11's module named common. This file must be imported as shared.
    import bench
    assert bench.PANEL == panel
    return bench
