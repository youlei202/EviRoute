"""Exploratory follow-up. Apply the existing E13 joint review to reserved empty pairs."""

import sys
from contextlib import closing
from pathlib import Path
from collect import b, generate, observe, p, MODELS
from rank import dump


def prepare(work, model):
    prompts = []
    mapping = []
    items = p.read(work / "reserved/public.jsonl")
    calls = p.read(work / f"holdreview_{model}.sealed.gz")
    for item, record in zip(items, calls, strict=True):
        assert record["id"] == item["id"] and record["db"] == item["db"]
        if "pair" not in record or not record["features"][0]:
            continue
        paid = dict(
            raw=record["raw"], prefix=[dict(sql=q, **record["observed"][q]) for q in record["pair"]]
        )
        query, plan = p.inv.request(item, paid)
        with closing(p.snapshot(p.dbpath(work, "reserved", item["db"]))) as cx:
            result, log = p.probe(cx, item["schema"], query)
        details = (
            p.inv.report(plan, result, item["question"])["joint"] if result is not None else ""
        )
        prompt = p.render(item, paid, "pair", details)
        old = {h: k for k, h in record["hashes"].items()}
        key = old.get(p.digest(prompt))
        if key is None:
            key = f"{item['id']}-joint"
            prompts.append(dict(id=key, prompt=prompt))
        mapping.append(
            dict(id=item["id"], key=key, failed=log["failed"], checks=list(map(len, plan)))
        )
    print(model, len(mapping), len(prompts), p.lines(work / f"holdchecks_{model}.jsonl", prompts))
    p.freeze(work / f"holdchecks_{model}.map.gz", mapping)


def finish(work, model):
    gen = generate(work, "holdchecks", model)
    mapping = {r["id"]: r for r in p.read(work / f"holdchecks_{model}.map.gz")}
    items = p.read(work / "reserved/public.jsonl")
    calls = p.read(work / f"holdreview_{model}.sealed.gz")
    outcomes = []
    for item, record in zip(items, calls, strict=True):
        if item["id"] not in mapping:
            continue
        row = mapping[item["id"]]
        key = row["key"]
        v = gen.pop(key) if key in gen else record["decisions"][key]
        q = v["sql"]
        obs = record["observed"]
        if q and q not in obs:
            with closing(p.snapshot(p.dbpath(work, "reserved", item["db"]))) as cx:
                obs[q] = observe(cx, b.visible(item["schema"]), q)[0]
        bag = (obs[q]["label"] if q else None) or obs[record["pair"][0]]["label"]
        cost = 3 + int(bool(q and q not in record["pair"]))
        tokens = sum(record["draft_tokens"]) + v["request_tokens"] + v["output_tokens"]
        outcomes.append((item["id"], bag, cost, tokens, row["failed"], row["checks"]))
    assert len(outcomes) == len(mapping) and not gen
    p.freeze(work / f"holdchecks_{model}.sealed.gz", outcomes)
    refs = list(p.read(work / "reserved/refs.gz"))
    records = []
    for i, bag, cost, tokens, failed, checks in outcomes:
        assert refs[i]["id"] == i and bag is not None
        records.append([i, int(refs[i]["label"] == bag), cost, tokens, failed, checks])
    dump(Path(__file__).parent / "data" / f"checks_{model}.jsonl.gz", records)


if __name__ == "__main__":
    phase = {"prepare": prepare, "finish": finish}[sys.argv[2]]
    for m in MODELS:
        phase(Path(sys.argv[1]), m)
