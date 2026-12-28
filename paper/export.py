"""Export the paper's portable, SQL-free inputs from a verified E14 archive.

This optional step runs beside the full study tree. The published inputs are
sufficient for reproduce.py, which does not import this module.
"""
import argparse
import gzip
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "studies/repair_e14"))

import receipts
import score
import fixed_analysis
from cross import replay_issues


def filter_name(sql, initial):
    """Human-readable labels for the two worked examples in Table 8 only."""
    if sql == initial:
        return "Keep"
    if "user_category_code = 'Senior Citizen'" in sql:
        return "User"
    if "age_category_description = 'Over 60 years of age.'" in sql:
        return "Age"
    raise ValueError("Unrecognized filter in the worked example")


def export_group(panel, model):
    # The original evaluator resolves invalid proposals, reuse and fallbacks.
    maps, info, wanted = receipts.mappings(panel, model)
    generation = receipts.generation(panel, model, info, wanted)
    refs = receipts.read(receipts.OLD / panel / "references.jsonl.gz")
    decisions = receipts.read(receipts.ROOT / "decisions" / f"{panel}_{model}.jsonl.gz")
    original = (fixed_analysis.validate(panel) if model == "Gemma31B"
                else score.orig.load(panel, model))
    drift = replay_issues(panel, model)
    group_ids = {}
    for layout, old, extra, ref, row in zip(
            maps, receipts.base(panel, model), decisions, refs, original, strict=True):
        assert len({(x["db"], x["id"]) for x in (layout, old, extra, ref, row)}) == 1
        # Identify equal result bags within this request. IDs have no meaning
        # between requests. A missing result remains distinct from an empty bag.
        labels = {}

        def bag(v):
            return None if v is None else labels.setdefault(v, len(labels) + 1)

        pool = []
        for sql in dict.fromkeys(old["raw"]):
            result = old["observed"][sql]
            pool.append([bag(result["label"]), result["cols"], result["rows"]])
        record = dict(id=row["id"], db=row["db"], source=row["source"], pool=pool,
                      verified_group=group_ids.setdefault(row["gold_group"], len(group_ids)),
                      reference=bag(ref["label"]), reference_rows=ref["rows"],
                      ordered_ref=row["ordered_ref"], recoverable=any(ref["contains_" + model]),
                      replay_issue=row["id"] in drift)
        for branch in ("main", "pair"):
            if branch not in layout:
                continue
            trace = old[branch]
            report = score.entry(layout, generation, old, extra, ref, row, branch)
            details = layout[branch]
            prompts = {}
            view = dict(kind=details["kind"], early=report["early"],
                        prompts={k: prompts.setdefault(details["hashes"][k], len(prompts))
                                 for k in ("Q", "B", "C")},
                        sizes=details["sizes"], max_chars=report["max_chars"],
                        same_action=report["same_action"])
            # Store a local answer identity and measured costs. Correctness is
            # computed again on the reader's machine using the reference ID.
            view["answers"] = {key: [bag(r["label"]), r["sql"], r["tokens"]]
                               for key, r in report["hits"].items()}
            use_guard = branch == "main"
            for name in ("joint", "selective"):
                style = trace["route"] if name == "selective" else name
                step = trace["steps"][style]
                if use_guard and trace["early"]:
                    chosen = trace["initial"]
                else:
                    chosen = step["guarded" if use_guard else "choice"]
                label = old["observed"][chosen]["label"] if chosen else None
                arm = (("safe_joint" if name == "joint" else "selective")
                       if use_guard else "pair_" + name)
                outcome = row["hits"][arm]
                assert bool(label and label == ref["label"]) == outcome["hit"]
                view["answers"][name] = [bag(label), outcome["sql"], outcome["tokens"]]
            if branch == "pair" and "alt" in row:
                view["fixed_qwen_hit"] = row["alt"]["pair_profile"]["hit"]
            if (panel, model, branch) == ("spider", "32B", "pair") and row["id"] in (1436, 1437):
                observed = receipts.observations(old, extra)
                view["example"] = {}
                for arm in ("Q", "B", "C"):
                    sql = report["hits"][arm]["choice"]
                    view["example"][arm] = [filter_name(sql, trace["initial"]), observed[sql]["rows"]]
            record[branch] = view
        yield record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="new directory outside the frozen inputs")
    path = parser.parse_args().destination
    if not __debug__:
        raise SystemExit("Run without -O so the study checks are active.")
    if not (receipts.ROOT / "predictions.sha256").is_file():
        raise SystemExit("Export requires the full archive. For the shared package run paper/reproduce.py.")
    score.validate()
    path.mkdir(parents=True, exist_ok=False)
    for panel, model in receipts.GROUPS:
        out = path / f"{panel}_{model}.jsonl.gz"
        with out.open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as fp:
            for record in export_group(panel, model):
                fp.write((json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n").encode())
        print(out.name, flush=True)


if __name__ == "__main__":
    main()
