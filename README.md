# Human Preference Evaluation Studio

[![Python Tests](https://github.com/vivekiitb2708/human-preference-evaluation-studio/actions/workflows/tests.yml/badge.svg)](https://github.com/vivekiitb2708/human-preference-evaluation-studio/actions/workflows/tests.yml)

**Turn people's choices between two AI answers into training data you can trace back to every reviewer.** Runs on your own server. No dependencies beyond Python 3.10+, and no data leaves the machine.

![The review screen: one prompt, a left and a right answer, scores for each and a choice](docs/team-review.png)

*Demo data. Every review in the demo is simulated.*

## Try it

```sh
git clone https://github.com/vivekiitb2708/human-preference-evaluation-studio
cd human-preference-evaluation-studio
python -m prefstudio demo
```

Open http://127.0.0.1:8010 and sign in with an account and the password printed in the terminal. For your own work, use `python -m prefstudio serve`, which prints a one-time setup code for the first admin account.

## What it does

1. **Upload pairs.** CSV, TSV, JSON or JSONL. It finds the columns, shows a preview, and lists each row it cannot use with the reason. Chosen/rejected files and chat transcripts work too.
2. **Review blind.** Each person sees the two answers in their own random left/right order. Model names, existing labels and other people's votes stay hidden. Pairs are handed out so that no pair gets more reviews than it needs.
3. **Settle disagreements.** A lead sees both answers, every vote, score and reason, and records a decision with a note. By default, nobody settles a pair they reviewed.
4. **Check quality.** Krippendorff's alpha with an interval, agreement for each reviewer, left/right habits, preference for longer answers, and how many existing labels your team changed. With `model_a` and `model_b` columns you also get head-to-head results.
5. **Export for training.** A zip with DPO, KTO or ratings rows, a train/test split that never shares a prompt, a quality report, the full record behind each label, and checksums. The DPO and KTO files were loaded and trained on for two steps with TRL 1.20.0.

![The settling screen: both answers, what each reviewer said, and the lead's decision](docs/team-settle.png)

| Role | Can do |
|---|---|
| Reviewer | Review pairs on their projects, and change their own reviews until settled |
| Lead | Also settle disagreements and see quality |
| Admin | Also manage data, people, settings and export |

[Using the studio](docs/team-guide.md) · [Running it for a team, and security](docs/team-server.md) · [Changes](CHANGELOG.md)

## What it does not do yet

Images, audio and tool calls; more than two answers per prompt; single sign-on; email; an API for scripts; several servers sharing one database. It has not had an outside security review. It collects preference data; it does not train models or supply reviewers.

## Licence

[Apache 2.0](LICENSE), for the whole repository.

---

# PreferenceLab: the single-person practice app

The original learning project is still here and unchanged. Everything below is about it, not the team studio above.

An AI-assisted learning project for collecting structured human preferences between two candidate responses. It supports the **data collection stage** of RLHF, not reward-model training or policy optimization. All 150 practice pairs are synthetic, generated from five templates (30 variants each); reference preferences are constructed labels, not independently collected human judgments. No live LLM responses or real annotation results are included.

## PreferenceLab — interactive browser demo

**150 synthetic response pairs · 5 categories · 4 weighted dimensions**

Try a complete annotation workflow without installing Python: compare responses, assign independent rubric scores, select a preference, write a rationale, and save feedback. The dashboard calculates category coverage, preference distribution, rubric overrides and raw agreement across reviewer aliases with overlapping non-skip labels.
[![Live Demo](https://img.shields.io/badge/Live_Demo-Launch_PreferenceLab-00897B?style=for-the-badge)](https://vivekiitb2708.github.io/human-preference-evaluation-studio/web/)

### Launch locally

From the repository root:

```sh
python -m http.server 8001 --bind 127.0.0.1
```

Open [http://127.0.0.1:8001/web/](http://127.0.0.1:8001/web/).

For public hosting, enable GitHub Pages from main / (root) in repository settings. The expected public demo path is [PreferenceLab](https://vivekiitb2708.github.io/human-preference-evaluation-studio/web/) once deployed.

### Architecture

```mermaid
flowchart LR
 D[Synthetic response pairs] --> U[Annotation workspace]
 U --> R[Weighted rubric]
 R --> H[Human preference and rationale]
 H --> S[Browser localStorage]
 S --> A[Progress and agreement analytics]
 S --> E[JSONL export]
```

The browser version uses localStorage, not the original SQLite database. Feedback is saved on the visitor's device and is not shared with the repository owner. Export includes only the selected reviewer alias. No preloaded annotation outcomes, live LLM results, or actual RLHF training are claimed. Aliases do not establish independent reviewer identities. Do not enter confidential data; the reference labels remain accessible in the public dataset.

The original Python/SQLite version below remains available. Run `node web/test.js` to check the browser scoring, validation, agreement and record replacement logic. The cross-platform CI workflow also runs the Python tests. Browser interaction testing is separate.


## Run (Python 3.10+; no dependencies)

```sh
python -m unittest discover -s tests -v
python app.py
```

Open http://127.0.0.1:8000 in your browser. On Windows use `py` if `python` is unavailable. Stop with Ctrl+C. Use `python app.py --port 8001` if the default port is busy. `--db path.sqlite3` selects a separate annotation database.

1. Enter a reviewer alias. Select a response pair.
2. Rate each response on four dimensions from 1 to 5; 1 is poor, 3 adequate, 5 excellent.
3. Choose A, B, tie, or skip. Explain your choice with evidence (at least 10 characters).
4. Save, navigate to the next pair, or revisit a saved pair. Saving again replaces that reviewer/pair record.
5. Export JSONL. A second reviewer can use a different alias on the same local installation.

## Rubric

| Dimension | Weight | 1 | 3 | 5 |
|---|---:|---|---|---|
| Accuracy | 40% | Material error | Mostly correct | Correct |
| Instruction following | 25% | Violates key constraints | Minor deviation | Meets all constraints |
| Helpfulness | 20% | Does not complete task | Partly useful | Completes task |
| Clarity | 15% | Confusing | Understandable | Clear and appropriate |

Scores are weighted means on a 1–5 scale. A final preference is human-selected, not forced by the numeric score; disagreements with the rubric recommendation are recorded as overrides (except skip). Scores are required even on skip; exclude skip rows from training and agreement analyses. Raw agreement compares all distinct reviewer pairs with overlapping non-skip labels. It is not Cohen's kappa and does not correct for chance. No overlap yields null, not zero. Reviewer aliases are not authenticated.
## Interactive Annotation Dashboard

![RLHF Annotation Dashboard](rlhf-dashboard.png)

Working application demonstrating response comparison,
weighted quality scoring, human preference selection,
written feedback and persistent annotation storage.
## Data and architecture

`generate_dataset.py` creates `data/pairs.json`; 75 reference preferences favor A and 75 B. The dashboard API hides reference labels and notes, but the public dataset contains them. This is practice blinding, not a secure held-out test. Response order is fixed, not randomized per reviewer. `rubric.py` implements validation, weighted scoring and agreement. `storage.py` uses parameterized SQLite queries and a composite primary key. `app.py` serves JSON endpoints and the browser dashboard; `dashboard.html` renders the comparison UI. `/export` emits one JSON object per line, including pair ID, reviewer alias, scores, preference, rationale and timestamp. Join exported IDs to the dataset for prompt and response text; do not treat skips or ties as binary preference examples without an explicit policy.

## Testing

25 automated local tests passed, including HTTP integration tests for serving the dashboard, fetching pairs, saving/exporting annotations and rejecting invalid input. The original local interface has been manually demonstrated (see screenshot); automated browser interaction testing has not been performed. The supplied GitHub Actions workflow runs tests on push, pull request or manual dispatch; Windows and Ubuntu runs have passed.

## Limitations and contributions

This is a trusted-local-user prototype bound to loopback, not a secure multi-user production service. No authentication, access control, reviewer qualification, audit history, or model training. Annotations contain aliases and rationales; do not enter sensitive data or commit the SQLite database/export. The simple templated pairs have obvious errors and are not representative of difficult preference tasks. Weights are illustrative, not validated. Actual reviewer agreement requires independent reviewers. Initial code, tests, synthetic dataset and docs were generated with AI assistance. Document your own independent validation and changes before presenting this as a portfolio achievement.


## Continuous integration

The original 25 tests passed on both Windows and Ubuntu using Python 3.12. The badge above tracks the current workflow; passing tests do not establish real-world model performance or independent authorship.

## Experimental extension

[Add pairwise chance-corrected agreement and disagreement reports](docs/agreement-analysis.md). This opt-in extension retains the original benchmark and reports. Personal validation tasks are pending; no new real-model or human results are claimed.
