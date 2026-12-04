# Interview learning guide

## Follow one annotation end to end

1. Run `python app.py`. The server binds to localhost and creates a SQLite database.
2. The browser requests `/api/pairs`; the server strips reference fields. The browser renders prompt and candidates with textContent, not HTML injection.
3. Each side has four integer scores. With accuracy=5, instruction=4, helpfulness=3 and clarity=2, the weighted score is (5*40 + 4*25 + 3*20 + 2*15)/100 = 3.90.
4. The browser sends the reviewer alias, pair ID, both score objects, final preference and rationale to POST `/api/annotations`. The server independently validates and recomputes scores; it does not trust a client-supplied total.
5. SQLite stores a JSON payload under (pair_id, reviewer). The composite key prevents duplicate current labels. Saving again updates the record, not an audit history.
6. GET `/api/annotations` returns saved records and raw agreement. `/export` downloads JSONL, a format suitable for downstream processing after joining pair IDs to the dataset.

## Interview questions

**What is RLHF?** Reinforcement learning from human feedback commonly includes collecting preferences, learning a reward signal and optimizing a policy. This project implements preference collection only. Other approaches such as direct preference optimization can use preference data without a separately trained reward model.

**Why pairwise comparison?** Relative judgments can be easier than assigning absolute quality; however, order effects and reviewer bias still matter.

**Why weighted rubrics?** They make evaluation criteria explicit and reproducible. Here correctness gets the largest weight; those weights are design choices, not empirically calibrated. A human can override the numerical recommendation and explain why.

**How is agreement computed?** For each item compare each pair of distinct reviewers who did not skip. With A, A, B there are three comparisons and one match, giving 33.3% raw agreement. It is not chance-adjusted.

**How is bias controlled?** Reference labels are hidden in the UI and positions are balanced across the dataset. The public reference file and fixed orientation mean the design is not a secure blinded experiment. Future work: counterbalance per reviewer, independent instructions and difficult held-out tasks.

**Why SQLite?** Local persistence without a database service, parameterized SQL, and unique keys. A production annotation system needs authentication, permissions, audit logs, concurrency/load testing and privacy controls.

**What did you actually evaluate?** The code and synthetic dataset structure passed local unit/API tests. No real model preference measurements or reward-model training have been performed. Explain your own contributions truthfully.

## Independent exercises

- Annotate ten pairs, writing specific rationales. Export JSONL and inspect each record.
- Ask another consenting reviewer to independently annotate the same ten pairs, without showing them your labels. Compute and interpret raw agreement; discuss disagreements.
- Author 20 genuinely distinct examples, including both-good, both-bad, ambiguous and multi-turn tasks. Document reference judgments and disagreements.
- Add a CSV exporter with tests; add explicit rubric anchors for scores 2 and 4.
- Implement randomized response orientation while preserving canonical labels and test the mapping.
- Write a dated contribution log, report actual results and identify limitations. Do not invent reviewer data or model performance.
