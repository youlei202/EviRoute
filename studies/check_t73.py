"""Reconcile only the published T7.3 summaries. No case material and no downloads."""

import json
from collections import Counter
from hashlib import sha256
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "results/studies"
BASE = ROOT / "t73"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    def unique(items):
        require(len(dict(items)) == len(items), "duplicate JSON field")
        return dict(items)

    return json.loads(path.read_text(), object_pairs_hook=unique)


def roster(freeze, slots):
    checksum = sha256(
        json.dumps(slots, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    require(
        checksum
        == freeze["slot_sha256"]
        == "7a1bdef90f8fa40768e4813a5d14b74e0f2d8dad82df4c94224d2dea058f85f8",
        "T6 roster changed",
    )
    cases = {row["case"] for row in slots}
    require(
        len(cases) == 18
        and freeze["sources"] == {"pipeline": 6, "retail": 6, "copperline": 6},
        "cohort changed",
    )
    grid = set(product(cases, freeze["models"], freeze["arms"], freeze["seeds"]))
    require(
        len(grid) == len(slots) == freeze["slots"] == 432
        and grid == {(r["case"], r["model"], r["arm"], r["seed"]) for r in slots},
        "unbalanced",
    )
    require(
        freeze["accepted_logs"] == 0 and not freeze["ready"] and not freeze["frozen"],
        "T6 receipt status changed",
    )
    return {
        "cases": len(cases),
        "expected_slots": len(slots),
        "sources": freeze["sources"],
        "approved": False,
        "logs": 0,
        "pending": freeze["pending_attestations"],
    }


def controls(data):
    seen = set()
    originals = set()
    keys = Counter()
    for s in data["scales"]:
        for w in s["windows"]:
            require(
                sum(w["eligible_fanout"].values()) == w["eligible"], "eligibility count"
            )
            for row in w["checks"]:
                seen.add(
                    (s["sf"], w["days"], row["omit"], row["expand"], row["action"])
                )
                for side in ("missing", "excess"):
                    d = row[side]
                    require(
                        all(type(v) is int and v >= 0 for v in d.values()),
                        "invalid count",
                    )
                    require(
                        d["before"] == d["cleared"] + d["persistent"]
                        and d["after"] == d["introduced"] + d["persistent"],
                        "inconsistent residual",
                    )
                clean = not (row["omit"] or row["expand"])
                changed = bool(row["missing"]["before"] or row["excess"]["before"])
                require(
                    changed == (row["observed_sha256"] != w["reference_sha256"])
                    and not (changed and clean),
                    "incorrect reference",
                )
                compliant = not (row["missing"]["after"] or row["excess"]["after"])
                require(
                    compliant
                    == row["compliant"]
                    == (row["after_sha256"] == w["reference_sha256"]),
                    "incorrect decision",
                )
                keys["configurations"] += 1
                originals.add(row["observed_sha256"])
                modified = row["observed_sha256"] != row["after_sha256"]
                keys["changed_by_action"] += int(modified)
                keys["changed_to_compliant"] += int(modified and compliant)
                keys["after_compliant"] += int(compliant)
                keys["clean_controls"] += int(clean)
                keys["after_introduced"] += int(
                    bool(row["missing"]["introduced"] or row["excess"]["introduced"])
                )
                keys["silent_mutations"] += int(not clean and not changed)
    keys["distinct_original_bags"] = len(originals)
    expected = set(
        product(
            ("0.01", "0.1", "1"),
            (7, 92),
            (False, True),
            (False, True),
            ("one_per_order", "include_first_day"),
        )
    )
    require(
        seen == expected
        and keys["configurations"] == len(expected)
        and all(data[k] == n for k, n in keys.items()),
        "missing or duplicated condition",
    )
    return {"families": 1, **keys}


def coverage(data):
    catalog, probe, models, first, extra, cohort = (
        data[k]
        for k in ("catalog", "probe", "models", "replay", "boundary", "candidates")
    )
    require(
        sha256((BASE / "catalog.json").read_bytes()).hexdigest()
        == probe["catalog_sha256"],
        "asset metadata drift",
    )
    require(set(probe["sources"]) == set(catalog), "missing repo")
    entries = {}
    assets = 0
    for name, c in catalog.items():
        rows = probe["sources"][name]["entries"]
        require(
            set(rows) == c["projects"].keys() | c["databases"].keys(),
            "unmatched assets removed",
        )
        for key, spec in c["databases"].items():
            require(
                rows[key].get("opened")
                and rows[key]["verified_bytes"] == spec["bytes"],
                "not readable",
            )
            assets += 1
        for key, v in rows.items():
            require(key not in entries, "environment collision")
            entries[key] = v
    second = extra["published_boundary"]
    cand = {n for n, e in entries.items() if e["candidate"]}
    require(
        cand == set(models) == set(first) == set(second) == set(cohort["environments"]),
        "preflight universe changed",
    )
    for name in sorted(cand):
        a, b, c = first[name], second[name], cohort["environments"][name]
        require(
            a["sql"]
            == models[name]["sql"]
            == entries[name]["model_sql_files"]
            == sum(b["outcomes"].values())
            == a["replayed"] + sum(a["rejected"].values()),
            "model denominator",
        )
        rows = [x for x in cohort["models"].values() if x["environment"] == name]
        require(
            c["models"] == len(rows)
            and c["structural"] == sum(x["relational_screen"] for x in rows),
            "roster count",
        )
        for mode, target in (
            ("source", a["nonempty"]),
            ("boundary", b["nonempty_equal"]),
        ):
            require(
                sum(mode in r["modes"] for r in rows) == target, "unaccounted replay"
            )
    out = {
        "db_files": assets,
        "matched_environments": len(cand),
        "sql_files": sum(x["sql"] for x in models.values()),
        "source_replays": sum(x["replayed"] for x in first.values()),
        "equal_nonempty_from_intermediates": sum(
            x["nonempty_equal"] for x in second.values()
        ),
        "unequal_from_intermediates": sum(
            x["outcomes"].get("different_bag", 0) for x in second.values()
        ),
        "environments_with_models": sum(
            bool(x["models"]) for x in cohort["environments"].values()
        ),
        "environments_with_structural": sum(
            bool(x["structural"]) for x in cohort["environments"].values()
        ),
        **cohort["counts"],
    }
    require(
        cohort["pending_task_review"]
        and out["models"]
        == len(cohort["models"])
        == sum(c["models"] for c in cohort["environments"].values()),
        "not a model roster",
    )
    require(
        out["structural"]
        == sum(r["relational_screen"] for r in cohort["models"].values())
        and out["structural_and_single_key"]
        == sum(
            r["relational_screen"] and r["single_key_check"]
            for r in cohort["models"].values()
        ),
        "key or structure counts",
    )
    return out


def report():
    names = (
        "catalog",
        "probe",
        "models",
        "open",
        "replay",
        "boundary",
        "candidates",
        "scale",
    )
    data = {k: read(BASE / (k + ".json")) for k in names}
    trial = roster(read(ROOT / "t6/freeze.json"), read(ROOT / "t6/freeze_slots.json"))
    csv = [row for v in data["open"].values() for row in v["csv"].values()]
    reports = sum(
        x["reports"] for x in read(ROOT / "t71/summary.json")["samples"].values()
    )
    return {
        "t6_external": trial,
        "t71_reports_development_only": reports,
        "public_base": coverage(data),
        "csv_files": dict(Counter(x["status"] for x in csv)),
        "controlled": controls(data["scale"]),
        "new_evaluation_tasks_admitted": 0,
        "sha256": {
            k: sha256((BASE / (k + ".json")).read_bytes()).hexdigest() for k in names
        },
    }


if __name__ == "__main__":
    print(json.dumps(report(), ensure_ascii=False, sort_keys=True, indent=2))
