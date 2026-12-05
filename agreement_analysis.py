"""Analyze canonical A/B/tie labels from exported annotation records.

Pairwise Cohen's kappa is computed on overlapping non-skip items only.
No inference about reviewer independence or identity is made.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

LABELS = ("A", "B", "tie")


def cohen_kappa(pairs: list[tuple[str, str]]) -> dict:
    if any(a not in LABELS or b not in LABELS for a, b in pairs):
        raise ValueError("Kappa requires canonical A/B/tie pairs")
    n = len(pairs)
    if not n:
        return {"overlap": 0, "observed": None, "expected": None, "kappa": None}
    left = Counter(a for a, _ in pairs)
    right = Counter(b for _, b in pairs)
    agreements = sum(a == b for a, b in pairs)
    expected_numerator = sum(left[k] * right[k] for k in LABELS)
    denominator = n * n - expected_numerator
    return {"overlap": n, "observed": agreements / n,
            "expected": expected_numerator / (n * n),
            "kappa": (agreements * n - expected_numerator) / denominator if denominator else None}


def analyze(rows: list[dict]) -> dict:
    items = defaultdict(dict)
    reviewers = defaultdict(dict)
    seen = set()
    skipped = 0
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Annotation must be an object")
        item, reviewer, label = row.get("pair_id"), row.get("reviewer"), row.get("preference")
        if any(not isinstance(v, str) or not v.strip() or v != v.strip() for v in (item, reviewer)):
            raise ValueError("Invalid pair or reviewer ID")
        if label not in (*LABELS, "skip"):
            raise ValueError("Invalid preference")
        if (item, reviewer) in seen:
            raise ValueError("Duplicate annotation; resolve revisions before analysis")
        seen.add((item, reviewer))
        reviewers[reviewer]  # Retain reviewers with only skips.
        if label == "skip":
            skipped += 1
            continue
        items[item][reviewer] = label
        reviewers[reviewer][item] = label
    pairwise = []
    for left, right in combinations(sorted(reviewers), 2):
        overlap = sorted(reviewers[left].keys() & reviewers[right].keys())
        result = cohen_kappa([(reviewers[left][i], reviewers[right][i]) for i in overlap])
        pairwise.append({"reviewers": [left, right], **result})
    disagreements = []
    for item, votes in sorted(items.items()):
        counts = Counter(votes.values())
        if len(counts) > 1:
            disagreements.append({"pair_id": item, "reviewers": len(votes),
                                  "votes": dict(sorted(counts.items())),
                                  "status": "needs_adjudication"})
    return {"source": "supplied annotations; reviewer independence unverified",
            "annotations": len(seen), "skipped": skipped,
            "items_with_labels": len(items), "reviewer_aliases": len(reviewers),
            "pairwise": pairwise, "disagreements": disagreements}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annotations", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.annotations.read_text(encoding="utf-8").splitlines() if line.strip()]
    args.output.write_text(json.dumps(analyze(rows), indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
