"""Paired, distribution-free tests of two runs, seeded so the same runs give the same numbers."""

from __future__ import annotations

import math
import zlib
from collections.abc import Sequence

import numpy as np

RESAMPLES = 10_000
SEED = 0
# Cells of one resample block (resamples x pairs), so memory stays flat for large runs.
_BLOCK_CELLS = 2_000_000
# A resample within this relative rounding of the observed statistic ties with it.
_TIE = 1 - 1e-9


def generator(metric: str) -> np.random.Generator:
    """A generator of its own for each metric, seeded on its name.

    Adding a metric leaves the raw p-value and interval of every other metric as they
    were; the corrected p-values do change.
    """
    return np.random.default_rng([SEED, zlib.crc32(metric.encode("utf-8"))])


def mcnemar(a: Sequence[bool], b: Sequence[bool]) -> float:
    """Exact two-sided McNemar test: a binomial test on the pairs whose value flipped."""
    up = sum(1 for x, y in zip(a, b, strict=True) if not x and y)
    down = sum(1 for x, y in zip(a, b, strict=True) if x and not y)
    flips = up + down
    if flips == 0:
        return 1.0
    # The binomial tail in log space: exact integers grow too slowly to sum for large runs.
    whole = math.lgamma(flips + 1) - flips * math.log(2)
    terms = [
        whole - math.lgamma(k + 1) - math.lgamma(flips - k + 1) for k in range(min(up, down) + 1)
    ]
    peak = max(terms)
    log_tail = peak + math.log(sum(math.exp(term - peak) for term in terms))
    return min(1.0, 2 * math.exp(log_tail))


def sign_flip(differences: np.ndarray, rng: np.random.Generator) -> float:
    """Paired permutation test of the mean difference: each pair's sign flips at random.

    A zero difference flips to itself, and pairs of the same size flip as a binomial
    count, so each resample costs one draw per distinct size, not one per pair.
    """
    n = len(differences)
    observed = abs(differences.mean())
    if observed == 0:
        return 1.0
    sizes, counts = np.unique(np.abs(differences[differences != 0]), return_counts=True)
    hits = 0
    for size in _blocks(len(sizes)):
        heads = rng.binomial(counts, 0.5, size=(size, len(sizes)))
        totals = (2 * heads - counts) @ sizes
        hits += int((np.abs(totals) / n >= observed * _TIE).sum())
    return (hits + 1) / (RESAMPLES + 1)


def label_permutation(a: np.ndarray, b: np.ndarray, rng: np.random.Generator) -> float:
    """Paired permutation test of the distance between two label distributions.

    Each pair's two labels swap at random. ``a`` and ``b`` hold label codes 0..k-1. A
    pair of one label swaps to itself, and the pairs of one two labels swap as a binomial
    count, so each resample costs one draw per such couple, not one per pair.
    """
    observed = distribution_distance(a[None, :], b[None, :])[0]
    if observed == 0:
        return 1.0
    k = int(max(a.max(), b.max())) + 1
    moved = a != b
    couples, counts = np.unique(
        np.minimum(a[moved], b[moved]) * k + np.maximum(a[moved], b[moved]), return_counts=True
    )
    # Each couple (i, j) moves the count difference by +1 at i and -1 at j, or back.
    shifts = np.zeros((len(couples), k))
    shifts[np.arange(len(couples)), couples // k] = 1
    shifts[np.arange(len(couples)), couples % k] = -1
    hits = 0
    for size in _blocks(len(couples) * k):
        heads = rng.binomial(counts, 0.5, size=(size, len(couples)))
        gaps = (2 * heads - counts) @ shifts
        distance = np.abs(gaps).sum(axis=1) / (2 * len(a))
        hits += int((distance >= observed * _TIE).sum())
    return (hits + 1) / (RESAMPLES + 1)


def distribution_distance(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Total variation distance between the label distributions of each row of a and b.

    The rows hold label codes 0..k-1. The distance is 0 for the same shares and 1 for no
    label in common.
    """
    labels = np.arange(int(max(a.max(), b.max())) + 1)
    count_a = (a[..., None] == labels).sum(axis=1)
    count_b = (b[..., None] == labels).sum(axis=1)
    distance: np.ndarray = np.abs(count_a - count_b).sum(axis=1) / (2 * a.shape[1])
    return distance


def bootstrap_mean(values: np.ndarray, rng: np.random.Generator) -> tuple[float, float]:
    """The 95% percentile interval of the mean of ``values`` resampled with replacement.

    A resample draws how often each distinct value appears (a multinomial), which is the
    same draw as picking ``n`` values one by one, at a cost of one count per distinct
    value, not one pick per pair.
    """
    n = len(values)
    distinct, counts = np.unique(values, return_counts=True)
    shares = counts / n
    means = np.concatenate(
        [rng.multinomial(n, shares, size=size) @ distinct / n for size in _blocks(len(distinct))]
    )
    low, high = np.percentile(means, [2.5, 97.5])
    return float(low), float(high)


def benjamini_hochberg(p_values: Sequence[float]) -> list[float]:
    """The p-values corrected for many comparisons (false discovery rate), same order."""
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    corrected = [0.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        index = order[rank - 1]
        running = min(running, p_values[index] * m / rank)
        corrected[index] = running
    return corrected


def holm(p_values: Sequence[float]) -> list[float]:
    """The p-values corrected for many comparisons (family-wise error), same order."""
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    corrected = [0.0] * m
    running = 0.0
    for rank, index in enumerate(order):
        running = max(running, min(1.0, p_values[index] * (m - rank)))
        corrected[index] = running
    return corrected


def _blocks(row_cells: int) -> list[int]:
    size = max(1, min(RESAMPLES, _BLOCK_CELLS // max(row_cells, 1)))
    blocks = [size] * (RESAMPLES // size)
    if RESAMPLES % size:
        blocks.append(RESAMPLES % size)
    return blocks
