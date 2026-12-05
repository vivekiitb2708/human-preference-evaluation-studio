# Annotation quality analysis

Raw agreement can be misleading when reviewers favor a particular label. The opt-in analyzer calculates unweighted pairwise Cohen's kappa on each reviewer pair's shared non-skip items, retains ties as a distinct category and identifies disputed items for adjudication. Kappa is undefined when there is no overlap or expected agreement equals one. Do not average pairwise values indiscriminately; overlap and label distributions differ. This is not a multi-rater reliability estimator.

Export canonical A/B labels from the existing local studio, then run `python agreement_analysis.py --annotations annotations.jsonl --output agreement-report.json`. Duplicate item/reviewer records are rejected; resolve revisions before analysis. The report contains reviewer aliases, so inspect it before sharing.

## Ownership exercise (pending)
Collect consented independent judgments for the same twenty response pairs from at least two people, blind model names and avoid revealing reference labels. Manually calculate kappa for a small subset and explain one disagreement. Do not publish reviewer identities or claim independence without evidence. Randomized presentation, persisted assignments, adjudication actions, configurable rubrics and multi-rater metrics are not yet implemented.
