"""Generate review prompts without labels, then seal the executed answers.

Run locally in the repository root with PYTHONHASHSEED=0. Only the JSONL
prompt lists are sent to the pinned GPU worker. References are processed
in a subsequent, separate command.
"""

import json
import os
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from studies.repair_e14 import prepare as p
from runtime import observe, b, freeze

MODELS = ("32B", "Gemma31B")
CAPS = ((1, 4), (2, 8), (4, 12), (6, 24))
FULL = "6x24"


def generate(work, stage, model):
    draft = stage == "holddraft"
    inp = work / (stage + ("" if draft else "_" + model) + ".jsonl")
    ids = [r["id"] for r in p.read(inp)]
    sha = p.checksum(inp)
    code = p.OLD / ("infer.py" if model == "Gemma31B" else "qwen_infer.py")
    out = {}
    shards = json.loads((work / f"{stage}_{model}_0.json").read_text())["shards"]
    for i in range(shards):
        stem = work / f"{stage}_{model}_{i}"
        meta = json.loads(stem.with_suffix(".json").read_text())
        data = stem.with_suffix(".jsonl")
        assert meta["input_sha"] == sha and meta["output_sha"] == p.checksum(data)
        assert meta["prompt_sha"] == p.checksum(p.OLD.parent / "repair_e11c/prompt.py")
        assert meta["code_sha"] == p.checksum(code)
        assert (meta["model"], meta["shards"], meta["shard"]) == (model, shards, i)
        assert (meta["seed"], meta["temperature"], meta["thinking"], meta["limit"]) == (
            11,
            0,
            0 if draft else 1536,
            4096 if draft else 3072,
        )
        assert meta["vllm"] == "0.26.0"
        part = list(p.read(data))
        assert {r["id"] for r in part} == set(ids[i::shards])
        assert len(part) == len(ids[i::shards]) == meta["count"]
        for r in part:
            assert r["id"] not in out
            out[r["id"]] = r
    assert len(out) == len(ids)
    return out


def features(item, raw, pre):
    # All features are available after two executions and before a probe.
    a, b0 = [re.findall(r"\w+|[^\s\w]", q["sql"].casefold()) for q in pre]
    x, y = set(a), set(b0)
    return [
        int(pre[0]["rows"] == 0),
        pre[0]["rows"],
        pre[0]["cols"],
        len(a),
        len(b0),
        len(x ^ y),
        len(x | y),
        (a + b0).count("join"),
        sum(s in {"=", ">", "<", "in", "like", "between", "is"} for s in a + b0),
        len(item["question"]),
        len(item["schema"]),
        len(raw),
    ]


def collect(cx, item, source, first):
    i = item["id"]
    record = dict(id=i, db=item["db"])
    texts = []
    allowed = b.visible(item["schema"])
    if first:
        raw = source["sql"]
        pair = list(dict.fromkeys(raw))[:2]
        record["draft_tokens"] = [source["request_tokens"], source["output_tokens"]]
        obs = {s: observe(cx, allowed, s)[0] for s in pair}
        record.update(raw=raw, observed=obs)
        if len(pair) < 2 or any(obs[s]["label"] is None for s in pair):
            return record, texts
        if len({(obs[s]["label"], obs[s]["cols"]) for s in pair}) > 1:
            return record, texts
    else:
        if not source["pair"]:
            return record, texts
        raw = source["raw"]
        obs = source["observed"]
        pair = source["pair"]["prefix"]
        assert list(dict.fromkeys(raw))[:2] == pair
    pre = [dict(sql=s, **obs[s]) for s in pair]
    paid = dict(prefix=pre, raw=raw)
    record.update(pair=pair, features=features(item, raw, pre), caps={}, hashes={})
    seen = {} if first else dict(source["frozen"])

    def schedule(key, body):
        prompt = p.render(item, paid, "pair", body)
        h = p.digest(prompt)
        if h not in seen:
            seen[h] = f"{i}-{key}"
            texts.append(dict(id=seen[h], prompt=prompt))
        record["hashes"][seen[h]] = h
        return seen[h]

    if first:
        record["mask"] = schedule("M", "")
    for tables, cols in CAPS[-1:] if first else CAPS:
        cap = f"{tables}x{cols}"
        p.inv.TABLES, p.inv.WIDTH = tables, cols
        choices = {
            "Q": p.sample_only(item, {"raw": [], "prefix": []}),
            "C": p.sample_only(item, paid),
        }
        diff = p.fields(choices["Q"][1]) != p.fields(choices["C"][1])
        row = dict(d=int(diff), ids={}, logs={})
        for arm, (sql, plan) in choices.items():
            if not first and cap != FULL and not diff and (arm == "C" or pre[0]["rows"]):
                continue
            t = time.perf_counter_ns()
            values, log = p.probe(cx, item["schema"], sql)
            log["us"] = (time.perf_counter_ns() - t) // 1000
            key = schedule(cap + arm, p.report(plan, values, item) if values is not None else "")
            row["logs"][arm] = log
            row["ids"][arm] = key
            if not first and cap == FULL:
                assert record["hashes"][key] == source["prompt_check"][arm], (i, arm)
        record["caps"][cap] = row
    return record, texts


def execute(cx, item, record, gen):
    if "pair" not in record:
        return record
    observed = record.setdefault("observed", {})
    allowed = b.visible(item["schema"])
    for g in gen.values():
        sql = g["sql"]
        if sql and sql not in observed:
            observed[sql] = observe(cx, allowed, sql)[0]
    record["decisions"] = gen
    return record


def job(args):
    work, panel, db, phase, part = args
    with closing(p.snapshot(p.dbpath(work, panel, db))) as cx:
        if phase == "prepare":
            return [collect(cx, item, r, panel == "reserved") for item, r in part]
        return [execute(cx, item, r, gen) for item, r, gen in part]


def discovery(panel, m):
    src = p.source(m) / panel / f"prefix_{m}.jsonl.gz"
    log = p.ROOT / "inputs" / f"{panel}test_{m}.jsonl.gz"
    meta = json.loads(log.with_suffix("").with_suffix(".json").read_text())
    assert p.checksum(src) == meta["prefix_sha"] and p.checksum(log) == meta["mapping_sha"]
    for r, x in zip(p.read(src), p.read(log), strict=True):
        assert (r["id"], r["db"]) == (x["id"], x["db"])
        if r["pair"]:
            hashes = x["pair"]["hashes"]
            r["prompt_check"] = hashes
            r["frozen"] = {hashes[a]: "old" + a for a in ("B", "C", "Q")}
        yield r


def run(work, panel, m, phase, workers):
    assert os.environ.get("PYTHONHASHSEED") == "0" and m in MODELS
    held = panel == "reserved"
    stage = "holdreview" if held else panel + "sweep"
    public = work / panel / "public.jsonl"
    info = json.loads((work / "prepare" / panel / "manifest.json").read_text())
    assert p.checksum(public) == info["public"]
    prompts = work / f"{stage}_{m}.jsonl"
    mapping = work / f"{stage}_{m}.map.gz"
    if phase == "prepare":
        if held:
            drafts = generate(work, "holddraft", m)
            records = [drafts[i] for i in range(len(drafts))]
        else:
            records = discovery(panel, m)
    else:
        assert phase == "finish"
        gen = generate(work, stage, m)
        records = p.read(mapping)
        expected = {x["id"]: p.digest(x["prompt"]) for x in p.read(prompts)}
    groups = defaultdict(list)
    for item, r in zip(p.read(public), records, strict=True):
        assert item["id"] == r["id"] and set(item) == {"id", "db", "question", "schema"}
        part = (item, r)
        if phase == "finish":
            keys = {k: h for k, h in r.get("hashes", {}).items() if not k.startswith("old")}
            assert all(expected.pop(k) == h for k, h in keys.items())
            part += (dict((k, gen.pop(k)) for k in keys),)
        groups[item["db"]].append(part)
    if phase == "finish":
        assert not gen and not expected
    tasks = [
        (work, panel, d, phase, rows[z : z + 8])
        for z in range(0, max(map(len, groups.values())), 8)
        for d, rows in groups.items()
        if z < len(rows)
    ]
    with ProcessPoolExecutor(workers) as pool:
        out = [x for block in pool.map(job, tasks) for x in block]
    if phase == "prepare":
        out.sort(key=lambda t: t[0]["id"])
        requests = [x for r, texts in out for x in texts]
        out = [r for r, texts in out]
        assert len({x["id"] for x in requests}) == len(requests)
        print(stage, m, len(requests), "prompts", p.lines(prompts, requests), flush=True)
        target = mapping
    else:
        out.sort(key=lambda r: r["id"])
        target = work / f"{stage}_{m}.sealed.gz"
    assert [r["id"] for r in out] == list(range(info["n"]))
    print(
        target.name,
        len(out),
        sum("pair" in r for r in out),
        "agreements",
        freeze(target, out),
        flush=True,
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]), *sys.argv[2:5], int(sys.argv[5]))
