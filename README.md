# Budget Amplification in Evidence-Guided SQL Review for Data Agents

Hongrun Ren, Yun Xiong, Haixu Xiong, Yangyong Zhu, and Lei You

[**Supplementary material (PDF, 16 pages)**](supplementary.pdf) · [Results and scripts](supplement/README.md) · [Exact quota algorithm](supplement/frontier.py)

When two SQL drafts agree on an empty result, a data agent can inspect sample
values and try again. Giving those requests priority may displace useful reviews
elsewhere. How many calls does the agent need to preserve the incumbent's score
with at least 95% probability for every admissible queue?

On BIRD with Gemma and a probe of one table and four columns, the incumbent
can already perform all its useful reviews with 70 calls. Increasing its cap
allows more neutral requests to enter the queue. When the upgraded agent
retains a uniform sample of that queue, useful reviews become easier to miss.

| Target | Incumbent cap fixed at 70 | Equal budgets | Amplification |
| --- | ---: | ---: | ---: |
| Preserve the score | 121 | 470 | 3.88× |
| Gain one correct answer | 123 | 627 | 5.10× |

Each entry gives the minimum number of calls for the upgrade to meet the
target at that quota and every larger quota. Probabilities refer to random
allocation on the same recorded batch. The [full results](tables/table3.csv)
cover two benchmarks, two models and four probe widths.

## Reproduce the results

Use Python 3.12 with the standard library, including SQLite. Both checks run
offline after cloning, require no GPU or API key and leave the checkout unchanged.

```bash
git clone https://github.com/youlei202/EviRoute.git
cd EviRoute
python3.12 -BS reproduce.py
```

The default run checks the three main tables, the queue rules, and the 722
points in Figure 4(b). To replay the recorded decisions, check input hashes,
rebuild plot coordinates and compare the quota algorithm with exhaustive
enumeration, run the full check.

```bash
python3.12 -BS reproduce.py --full
```

A successful run ends with `All requested checks passed.` Add `--verbose` for
the individual logs. To export the three tables and the two Figure 4(b) curves
to a new directory, run `python3.12 -BS supplement/main_results.py --output my-results`.

## Find a result

| Paper item | Data or figure | Implementation |
| --- | --- | --- |
| Table 1 | [Execution agreements](tables/table1.csv) | [Screening](studies/repair_e15/results/screen.csv) |
| Table 2 | [Expected gains by selector](tables/table2.csv) | [Selector evaluation](studies/repair_e15/evaluate.py) |
| Table 3 | [Fixed and equal budgets](tables/table3.csv) · [Typeset rows](tables/maincaps.tex) | [Frontier](supplement/frontier.py) · [Retention](supplement/retention.py) |
| Figure 1 | [Displaced repairs](figures/slots.tex) | [Queue audit](supplement/queue_audit.py) |
| Figure 2 | [System model](figures/system-model.tex) | [Example SQL](supplement/trace.sql) · [Prompts](supplement/messages/) |
| Figure 3 | [Budget frontier](figures/gemma-frontier.tex) | [Coordinate generator](supplement/plot_data.py) |
| Figure 4 | [Queue rules and database subsets](figures/empirical-deepdive.tex) · [Pool curves](figures/pool.csv) | [Selector paths](supplement/selector_paths.py) · [Pool probabilities](supplement/main_results.py) |
| Figure 5 | [Admission and retention](figures/mitigation.tex) | [Admission](supplement/admission.py) · [Retention](supplement/retention.py) |

For example, the following code computes the first row of the budget comparison
above from the counts in Table 3. `F[B]` gives the persistent quota for
incumbent cap `B`. A value of `N + 1` indicates infeasibility.

```python
from supplement.frontier import frontier, query

F = frontier(N=1239, p=16, z=54, ell=0, a=11, b=22, loss_other=33, c=0)
print(F[70], query(F, lambda k: k))  # 121 470
```

## Data and scope

The replay uses scored outcomes for Qwen3-32B and Gemma 4 31B IT.
Discovery includes 4,721 execution agreements on BIRD and Spider 1.0.
The reserved split contains 1,924 agreements from 14 other BIRD databases,
evaluated at the widest probe setting. The [data dictionary](supplement/README.md#data-dictionary)
defines the counts and the [record format](paper/DATA.md) describes the
per-request inputs.

The repository includes the [recorded histories](paper/data/), [study code](studies/),
[dataset sources and checksums](studies/repair_e13/sources.json), and
[model and environment details](paper/SOURCES.md). The replay uses the recorded
model decisions and measurements. Original databases, model weights and raw
SQL logs are separate from this distribution. The [supplement guide](supplement/README.md)
also describes the optional planner check and how to measure frontier runtime
on a new machine.

The [earlier studies](EARLIER_STUDIES.md) document the experiments that produced
the inputs. Their table and figure numbers belong to those studies.
