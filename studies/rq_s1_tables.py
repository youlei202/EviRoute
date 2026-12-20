"""Read-only reconstruction of S1 tables. --create writes new tables exactly once."""
import csv
import io
from hashlib import sha256
import sys
from collections import Counter, defaultdict

from rq_s1_replay import OLD, OUT, deliveries, read, tasks, verify_files


def table(name, rows):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    path = OUT/name
    if sys.argv[1:]:
        with path.open("x") as f:
            f.write(stream.getvalue())
    assert path.read_text() == stream.getvalue(), name


def main():
    jobs = tasks()
    inv = deliveries(jobs)
    verify_files(OLD/"SHA256SUMS")
    ref = read(OLD/"reference.json")
    # Check the actual embedded versions independently of the generator's inventory.
    public = read(OLD.parent/"phase5_design/requests.json")
    for req, delivery in inv.items():
        keys = ",".join('"'+k+'"' for k in public[req]["keys"])
        roster = public[req]["roster"]
        sql = delivery["sql"].strip()
        for j, expected in enumerate(ref["versions"][req]):
            prefix = (f'SELECT {j} AS candidate,(SELECT count(*) FROM "{roster}")-d AS missing,'
                      f't-d AS extra FROM (SELECT count(*) AS t,count(DISTINCT ({keys})) AS d FROM (')
            assert sql.startswith(prefix)
            version, end, sql = sql[len(prefix):].partition(") v) u")
            assert end and sha256(version.encode()).hexdigest() == expected
            if j + 1 < len(ref["versions"][req]):
                assert sql.startswith(" UNION ALL ")
                sql = sql.removeprefix(" UNION ALL ")
        assert not sql
    prior = read(OLD/"row-scores.json") | read(OLD/"models-scores.json")
    with (OLD/"deliveries.csv").open() as f:
        comparisons = list(csv.DictReader(f))
    assert len(comparisons) == len(prior) == len({r["slot"] for r in comparisons}) == 105
    actual = defaultdict(dict)
    for path in sorted((OUT/"observations").glob("*.json")):
        for req, entry in read(path).items():
            actual[req][path.stem] = entry
    assert set(actual) == set(ref["states"]) == set(inv)
    details, pairs, totals = [], [], defaultdict(Counter)
    counts = Counter()
    for job in jobs:
        req = job["request"]
        observations, truth = actual[req], ref["states"][req]
        assert set(observations) == set(job["states"].split("|")) == set(truth)
        inventory_ok = inv[req]["versions"] == ref["versions"][req]
        errors = set()
        exact = checked = equal = 0
        for state, rec in observations.items():
            expected = truth[state]["after"]
            assert len(expected) == len(inv[req]["versions"])
            checked += len(expected)
            errors.update(rec["flags"])
            if not rec["flags"]:
                assert inventory_ok and rec["values"] == expected
                exact += 1
            row = prior["p51-gen-"+req][state]
            if not row["flags"] and not rec["flags"]:
                equal += sum(a == b for a,b in zip(row["values"], rec["values"], strict=True))
        passed = exact == len(truth)
        details.append(dict(request=req, panel=job["panel"], versions=len(inv[req]["versions"]),
                            inventory_ok=inventory_ok, correct_bindings=exact, bindings=len(truth),
                            checked_versions=checked, same_as_row=equal, passed=passed,
                            failures="|".join(sorted(errors))))
        counts.update(bindings=len(truth), versions=checked, same_as_row=equal, passed=int(passed))
        for cmp in comparisons:
            if cmp["request"] != req:
                continue
            assert cmp["panel"] == job["panel"]
            cached = prior[cmp["slot"]]
            assert set(cached) == set(truth)
            n = sum(not x["flags"] for x in cached.values())
            assert n == int(cmp["states_correct"]) and len(cached) == int(cmp["states"])
            other = n == len(cached)
            outcome = ("both" if other else "replay_only") if passed else (
                "other_only" if other else "neither")
            method = cmp["model"]
            pairs.append(dict(request=req, panel=job["panel"], comparator=method,
                              seed=cmp["seed"], outcome=outcome, replay_flags=details[-1]["failures"],
                              other_flags=cmp["flags"]))
            totals[job["panel"],method,cmp["seed"]][outcome] += 1
    assert counts["bindings"] == 1047 and counts["versions"] == 3148
    assert len(pairs) == 105 and len(totals) == 21
    summary = []
    for (panel,method,seed), c in sorted(totals.items()):
        assert c.total() == dict(main=9,sensitivity=2,mechanism=4)[panel]
        summary.append(dict(panel=panel, comparator=method, seed=seed, requests=c.total(),
                            both=c["both"], replay_only=c["replay_only"],
                            other_only=c["other_only"], neither=c["neither"]))
    table("requests.csv",details)
    table("pairs.csv",pairs)
    table("summary.csv",summary)
    print(dict(counts))


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--create"]):
        raise SystemExit("Use --create once or no argument for read-only verification.")
    main()
