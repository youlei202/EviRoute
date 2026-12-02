# Budget-constrained diagnostic search with routing observations

## Research question

After a reconciliation alert, which ledger query should an agent buy? Several partitions could contain the offending payment. Each inspection is expensive, and the per-case budget rules out inspecting them all. A cheaper observation, such as a net-balance summary, can make one partition more promising than another. The observation leaves the exact diagnosis unresolved.

The question is **when paying for that observation and choosing a query after reading it yields more verified diagnoses than the best plan committed at intake**. A routing observation has value for acquisition only when its possible outcomes can change the relative value of affordable follow-up queries. A rise in confidence that something went wrong gives no reason by itself to change where the agent looks. Even an informative observation can cost too much if buying it displaces a valuable inspection.

## What the experiment establishes

In the controlled DuckDB experiment, an inspection costs two units and returns any duplicate payment IDs in the selected partition. A summary costs one unit and ranks the five partitions imperfectly because ordinary partial payments also affect net balances. At a three-unit cap, both policies bought the summary and inspected one partition. The fixed plan committed to the partition with the most verified cases over the entire holdout set. The adaptive policy inspected the partition with the highest observed net balance. Changing when the target was selected raised verified diagnoses from **57 to 124 of 256 cases**, a gain of **26.17 percentage points**. Both had to retrieve the record supporting the partition and exact payment ID. [Paired results](results/primary_pairs.csv)

The budget sweep locates the limits of that finding. With four units, a fixed plan can inspect two partitions and the gain falls to 4.30 points. At ten units, fixed coverage is complete. Giving both policies the coarse summary at intake lets the fixed plan follow the same ranking at the primary cap. A more detailed purchased summary routes every case to the correct partition, yet still requires a ledger read for the ID. These comparisons establish the mechanism on generated payment cases at the stated prices. How often it occurs with operational summaries and metered queries remains open. [Budget and information controls](results/budget_sweep.csv)

## The next experiment on a metered ledger

Retain the same diagnostic task for the first extension. Start with an overpayment alert and named candidate ledger partitions. Success requires retrieving the duplicate payment record and correctly reporting its partition and ID within the cap. A new source is relevant when it supplies an independently priced routing observation or a query that can retrieve that record. For example, an ingestion log that names a likely partition but omits the payment ID could serve as a routing observation. Establish the true partition and payment ID independently. Use those labels for fitting on discovery cases and scoring held-out runs.

| Work item | Evidence to collect |
| --- | --- |
| Establish what a case costs | Record the alert fields visible at intake, the summary available for purchase, and the price of each inspection. Measure the cheapest feasible bulk or indexed query as well. Choose a primary cap that funds the summary and a follow-up but rules out full coverage. |
| Test whether the observation changes query value | On discovery cases with known duplicate locations, estimate which partition most often yields the required record using intake information alone. Repeat for different summary outcomes. Record where the preferred partition changes and where partial settlements send the policy to the wrong partition. |
| Compare plans under the same cap | Give both policies the same intake fields, query access, batching options and verifier. Let the fixed plan choose its entire inspection set from intake information. Compare it with the simple summary-guided policy. Select plans on discovery cases and enumerate affordable fixed scopes where feasible to check the strength of the baseline. |
| Test the mechanism on held-out incidents | Freeze the price schedule, policies, cap and endpoint. Keep cases from the same incident together. Run both plans on each case. Repeat with the summary supplied at intake and with a cap that funds full coverage. As a further control, shuffle summaries among cases with comparable intake information while preserving prices to test whether matching the summary to its own case matters. |

## Evaluation and research decision

The primary result is the paired difference in the proportion of cases with an exact, record-supported diagnosis. Report successes unique to each policy, actual spending and uncertainty at the independent incident level. Publish the observation, chosen query and retrieved record reference for each run, together with the budget curve and the controls. The existing replay uses experimental prices. The extension needs measured receipts. [Executable comparison](evidence_acquisition/experiment.py)

Retain **10 percentage points** as the proposed minimum worthwhile gain for the metered study. Report the estimate and its uncertainty against that target. Further policy design is warranted where outcomes of the cheap observation favor different queries, the simple policy gains over a strong fixed plan, and its misses leave room for better routing. If intake metadata already identifies the target or an affordable bulk query retrieves all candidates, record that boundary alongside the positive cases.
