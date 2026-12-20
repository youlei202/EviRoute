"""Read GPU counters and pinned HF cache metadata. No CUDA context or downloads."""

import json
import os
import subprocess
import time
from pathlib import Path

# Revision, expected root-level weight files and bytes from the Hub files API.
# For Mistral only the native consolidated format is counted.
MODELS = {
    "Qwen/Qwen3-8B": ("b968826d9c46dd6066d109eabc6255188de91218", 5, 16381516776),
    "Qwen/Qwen3-32B": ("9216db5781bf21249d130ec9da846c4624c16137", 17, 65524328560),
    "Qwen/Qwen3.6-27B": ("1cda14dd71a3f47115850eb790f416f165da1cb5", 15, 55563006400),
    "openai/gpt-oss-120b": (
        "b5c939de8f754692c1647ca79fbf85e8c1e70f8a",
        15,
        65248893184,
    ),
    "mistralai/Mistral-Small-3.1-24B-Instruct-2503": (
        "68faf511d618ef198fef186659617cfd2eb8e33a",
        1,
        48022792280,
    ),
}


def tensor_names(path):
    """Check the header and end of data without reading tensor contents."""
    with path.open("rb") as stream:
        size = int.from_bytes(stream.read(8), "little")
        if not 0 < size <= 100_000_000:
            raise ValueError("invalid header size")
        header = json.loads(stream.read(size))
    header.pop("__metadata__", None)
    end = max(v["data_offsets"][1] for v in header.values())
    if 8 + size + end != path.stat().st_size:
        raise ValueError("file size mismatch")
    return header.keys()


def inspect_model(hub, name):
    revision, count, total = MODELS[name]
    root = hub / ("models--" + name.replace("/", "--")) / "snapshots" / revision
    record = {"revision": revision, "expected_files": count, "expected_bytes": total}
    if not root.is_dir():
        return dict(record, status="missing_revision")
    native = name.startswith("mistralai/")
    required = (
        ("params.json", "tekken.json")
        if native
        else (
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "model.safetensors.index.json",
        )
    )
    files = [
        p
        for p in root.glob(
            "consolidated.safetensors" if native else "model*.safetensors"
        )
        if p.is_file()
    ]
    record.update(files=len(files), bytes=sum(p.stat().st_size for p in files))
    if (
        len(files) != count
        or record["bytes"] != total
        or any(not (root / f).is_file() for f in required)
    ):
        return dict(record, status="missing_or_mismatched_files")
    try:
        actual = {}
        for path in files:
            for key in tensor_names(path):
                if key in actual:
                    raise ValueError("duplicate key")
                actual[key] = path.name
        if not native:
            index = json.loads((root / "model.safetensors.index.json").read_text())
            if index["weight_map"] != actual:
                raise ValueError("index mismatch")
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return dict(record, status="header_or_index_error")
    return dict(record, status="metadata_ok", tensors=len(actual))


def sample():
    fields = "index,name,memory.total,memory.free,utilization.gpu,driver_version"
    output = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=" + fields, "--format=csv,noheader,nounits"],
        text=True,
    )
    rows = []
    for line in output.splitlines():
        idx, name, total, free, busy, driver = map(str.strip, line.split(","))
        rows.append(
            {
                "index": int(idx),
                "name": name,
                "total_mib": int(total),
                "free_mib": int(free),
                "utilization_pct": int(busy),
                "driver": driver,
            }
        )
    return {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "gpus": rows}


if __name__ == "__main__":
    hub = Path(os.environ.get("HF_HUB_CACHE", Path.home() / "work/model-cache/hub"))
    samples = [sample()]
    models = {name: inspect_model(hub, name) for name in MODELS}
    for _ in range(2):
        time.sleep(1)
        samples.append(sample())
    print(json.dumps({"samples": samples, "models": models}, indent=2))
