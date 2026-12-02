# Research Brief

## Objective

Demonstrate the value of adaptive evidence acquisition for cross-source reconciliation. Give a data agent a fixed budget and test whether it verifies more payment discrepancies when it can choose its next data source after seeing a purchased observation. Keep the final verifier, case distribution, evidence interface, and billing rules common across policy classes.

The working mechanism is that a coarse summary changes which evidence is worth buying. A useful summary can narrow the plausible sources while leaving the exact offending payment or transformation unresolved. A targeted follow-up can then buy the evidence that supports the diagnosis.

## Starting evidence

In the five-partition DuckDB pilot, a one-unit summary followed by a two-unit ledger check verified 124 of 256 holdout cases. The best precommitted partition verified 57 while paying for the same summary and one check. The exact difference is 26.17 percentage points. At a cap of four units, the fixed plan can inspect a second partition and the gap drops to 4.30 points. At ten units, fixed coverage is complete. These are measurements on a synthetic fixture with a declared tariff. [Pilot results](results/budget_sweep.csv)

The pilot also isolates two important controls. Providing the routing summary with the initial alert lets a precommitted plan choose the same partition at the primary cap. A detailed summary that exposes the overpayment count identifies the correct partition in every generated case. A setting for algorithm research should leave meaningful uncertainty after inexpensive, operationally available checks.

## Task

1. **Build a reproducible reconciliation workload.** Start from an aggregate downstream alert and use two or more separately metered sources, such as a payment ledger, an ingestion log, and a transformation catalog. Include realistic alternatives such as duplicate ingestion, legitimate partial settlement or adjustment, and a join or filter error. Use independent ground truth for the offending record, batch, or transformation. Keep that truth available to the verifier. Document which details a practitioner receives at intake.
2. **Measure the evidence interface.** Record the incremental price of each admissible access path, including purchase overhead, bytes scanned, and latency where available. Include inexpensive metadata, indexes, predicate pushdown, and batched SQL when the system supports them. Choose a primary per-case cap based on the workload's costs. Include a lower cap and a cap where the strongest fixed plan can plausibly inspect every relevant source.
3. **Compare budget-matched policies.** Use the same initial input, acquisition tools, and final verification rule. The strongest fixed plan may use the case's initial metadata to choose and batch its complete acquisition scope. Optimize that plan on discovery data and enumerate or optimize affordable fixed scopes where feasible. Compare it with a simple summary-based policy and a policy that updates its choice of evidence after each purchase. Keep the simple policy in the study to measure how much room remains for algorithm design.
4. **Hold out incident families and verify the source of the gain.** Freeze the primary budget, policy variants, tariffs, and endpoint before looking at holdout results. Keep incidents arising from the same pipeline change together when splitting the workload. Replay policies on the same cases. Repeat the comparison with the first summary available at intake, with a more informative operational summary, and with affordable bulk verification where supported. Record when a new observation changes which source the policy buys.

## Evaluation and decision

The primary endpoint is the share of cases with an exact diagnosis supported by the required source evidence within the cap. A correct guess earns credit when the run also acquires a qualifying witness. Report paired wins and losses, spending, and the decision trace for every case. Estimate uncertainty at the independent incident or pipeline level and report the full budget curve alongside the primary comparison.

Use a **10 percentage point gain over the strongest fixed plan** as the proposed practical target at the primary cap. Report the estimated lift and its uncertainty so readers can judge the size of the gain. Continue policy-design work when a simple adaptive rule improves on the strong fixed plan and the acquired observations still leave recoverable misses. Treat a cheap operational summary or affordable bulk query that closes the gap as a result about the workload's evidence structure.

## Deliverables

- An executable case suite with documented starting information, approved observations, independent labels, and measured receipts.
- Reproducible fixed and adaptive policies with a shared endpoint verifier and a paired case log.
- A budget–success curve, confidence intervals, and the comparisons that isolate the contribution of observation-dependent acquisition.
- An error analysis of cases the simple adaptive rule misses, with evidence about which additional purchases can recover them.
