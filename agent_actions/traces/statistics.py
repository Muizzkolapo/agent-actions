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
# The bootstrap's random gather runs faster on blocks small enough to stay in cache.
_GATHER_CELLS = 500_000
# Up to this many cells (moved pairs, or couples, times labels) a dense product is the
# fastest label test; past it, summing each pair into its two labels is.
_DENSE_CELLS = 250_000
# A resample within this relative rounding of the observed statistic ties with it.
_TIE = 1 - 1e-9
# One binomial or multinomial count costs about as much as this many single picks, so a
# test counts by distinct value only when there are at most 1/_COUNTED as many as items.
_COUNTED = 16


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

    A zero difference flips to itself, so only the others flip. When few sizes repeat
    among them, the pairs of one size flip as one binomial count instead.
    """
    n = len(differences)
    observed = abs(differences.mean())
    if observed == 0:
        return 1.0
    nonzero = differences[differences != 0]
    sizes, counts = np.unique(np.abs(nonzero), return_counts=True)
    counted = len(sizes) * _COUNTED <= len(nonzero)
    hits = 0
    for size in _blocks(len(sizes) if counted else len(nonzero)):
        if counted:
            heads = rng.binomial(counts, 0.5, size=(size, len(sizes)))
            totals = (2 * heads - counts) @ sizes
        else:
            totals = 2 * (_coins(rng, size, len(nonzero)) @ nonzero) - nonzero.sum()
        hits += int((np.abs(totals) / n >= observed * _TIE).sum())
    return (hits + 1) / (RESAMPLES + 1)


def label_permutation(a: np.ndarray, b: np.ndarray, rng: np.random.Generator) -> float:
    """Paired permutation test of the distance between two label distributions.

    Each pair's two labels swap at random. ``a`` and ``b`` hold label codes 0..k-1. A
    pair of one label swaps to itself, so only the others swap. When few couples of
    labels repeat among them, the pairs of one couple swap as one binomial count instead.
    """
    observed = distribution_distance(a[None, :], b[None, :])[0]
    if observed == 0:
        return 1.0
    k = int(max(a.max(), b.max())) + 1
    moved = a != b
    couples, counts = np.unique(
        np.minimum(a[moved], b[moved]) * k + np.maximum(a[moved], b[moved]), return_counts=True
    )
    moved_count = int(moved.sum())
    counted = len(couples) * _COUNTED <= moved_count
    # Each moved pair (or couple) shifts the count difference by +1 at one label and -1
    # at the other, or back when it swaps.
    if counted:
        rows, low, high = len(couples), couples // k, couples % k
    else:
        rows, low, high = moved_count, a[moved], b[moved]
    dense = rows * k <= _DENSE_CELLS
    if dense:
        shifts = np.zeros((rows, k))
        shifts[np.arange(rows), low] = 1
        shifts[np.arange(rows), high] = -1
    else:
        plus, minus = _label_sums(low), _label_sums(high)
    hits = 0
    for size in _blocks(rows * k if dense else rows + k):
        if counted:
            weights = 2 * rng.binomial(counts, 0.5, size=(size, rows)) - counts
        else:
            weights = 2 * _coins(rng, size, rows) - 1
        if dense:
            gaps = weights @ shifts
        else:
            gaps = np.zeros((size, k))
            for (order, starts, labels), sign in ((plus, 1), (minus, -1)):
                gaps[:, labels] += sign * np.add.reduceat(weights[:, order], starts, axis=1)
        distance = np.abs(gaps).sum(axis=1) / (2 * len(a))
        hits += int((distance >= observed * _TIE).sum())
    return (hits + 1) / (RESAMPLES + 1)


def _label_sums(labels: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """How to sum columns by label: the column order, where each label starts, the labels.

    Each moved pair touches two labels only, so summing its column into them costs one
    pass over the pairs, where a dense pairs-by-labels product costs one per label.
    """
    order = np.argsort(labels, kind="stable")
    ordered = labels[order]
    starts = np.flatnonzero(np.r_[True, ordered[1:] != ordered[:-1]])
    return order, starts, ordered[starts]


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

    When few values repeat, a resample draws how often each distinct value appears (a
    multinomial), the same draw as picking ``n`` values one by one, but cheaper.
    """
    n = len(values)
    distinct, counts = np.unique(values, return_counts=True)
    if len(distinct) * _COUNTED <= n:
        shares = counts / n
        blocks = [
            rng.multinomial(n, shares, size=size) @ distinct / n for size in _blocks(len(distinct))
        ]
    else:
        blocks = [
            values[rng.integers(0, n, size=(size, n))].mean(axis=1)
            for size in _blocks(n, _GATHER_CELLS)
        ]
    means = np.concatenate(blocks)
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


def _coins(rng: np.random.Generator, rows: int, columns: int) -> np.ndarray:
    """Fair 0/1 coins, one per cell: the bits of random bytes, far cheaper than a choice."""
    packed = rng.integers(0, 256, size=(rows, -(-columns // 8)), dtype=np.uint8)
    return np.unpackbits(packed, axis=1, count=columns).astype(float)


def _blocks(row_cells: int, cells: int = _BLOCK_CELLS) -> list[int]:
    size = max(1, min(RESAMPLES, cells // max(row_cells, 1)))
    blocks = [size] * (RESAMPLES // size)
    if RESAMPLES % size:
        blocks.append(RESAMPLES % size)
    return blocks
