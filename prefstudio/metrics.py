"""Agreement and reviewer checks. Pure functions, no database."""
import math
import random
from collections import Counter
from functools import lru_cache


def alpha_from_patterns(patterns):
    """Krippendorff's alpha, nominal. patterns: [((n_a, n_b, n_tie), how many items)]."""
    total, by_label, disagreement = 0, [0, 0, 0], 0.0
    for counts, times in patterns:
        n = sum(counts)
        if n < 2:
            continue
        total += n * times
        for k in range(3):
            by_label[k] += counts[k] * times
        disagreement += times * (n * n - sum(c * c for c in counts)) / (n - 1)
    expected = total * total - sum(c * c for c in by_label)
    if not expected:
        return None  # No overlap, or only one label was ever used.
    return 1 - (total - 1) * disagreement / expected


@lru_cache(maxsize=64)
def alpha_interval(patterns, seed=20261226):
    """95% bootstrap interval, resampling items. None below 20 items: too few to be useful."""
    items = sum(times for _, times in patterns)
    if items < 20:
        return None
    rng = random.Random(seed)
    shapes, weights = zip(*patterns)
    rounds = 1000 if items <= 1000 else 300
    values = []
    for _ in range(rounds):
        value = alpha_from_patterns(list(Counter(rng.choices(shapes, weights, k=items)).items()))
        if value is not None:
            values.append(value)
    if len(values) < rounds * 0.9:
        return None
    values.sort()
    return [values[int(0.025 * len(values))], values[min(len(values) - 1, int(0.975 * len(values)))]]


def agreement(votes_by_item):
    """votes_by_item: iterable of label lists, skips already removed."""
    patterns, pairs, same = Counter(), 0, 0
    for votes in votes_by_item:
        if len(votes) < 2:
            continue
        counts = tuple(votes.count(k) for k in ("A", "B", "tie"))
        patterns[counts] += 1
        n = len(votes)
        pairs += n * (n - 1) // 2
        same += sum(c * (c - 1) // 2 for c in counts)
    ordered = tuple(sorted(patterns.items()))
    return {"items": sum(patterns.values()), "pairs": pairs,
            "raw": same / pairs if pairs else None,
            "alpha": alpha_from_patterns(ordered), "interval": alpha_interval(ordered)}


def binomial_p(k, n):
    """Exact two-sided probability of a split at least this uneven from a fair coin."""
    if not n:
        return 1.0
    low = min(k, n - k)
    log2 = math.log(2)
    tail = sum(math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) - n * log2)
               for i in range(low + 1))
    return min(1.0, 2 * tail)


def wilson(k, n):
    if not n:
        return None
    z = 1.959964
    p, d = k / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [max(0.0, mid - half), min(1.0, mid + half)]


def median(values):
    values = sorted(values)
    n = len(values)
    return None if not n else values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2
