"""The paired tests give known values and the same numbers on every run."""

import itertools

import numpy as np
import pytest

from agent_actions.traces import statistics as stats


def test_mcnemar_is_an_exact_binomial_test_on_the_flips():
    assert stats.mcnemar([True] * 10, [False] * 10) == pytest.approx(2 / 1024)
    assert stats.mcnemar([True] * 5 + [False] * 5, [False] * 5 + [True] * 5) == 1.0
    assert stats.mcnemar([True, False], [True, False]) == 1.0


def test_mcnemar_handles_thousands_of_flips():
    assert stats.mcnemar([False] * 3000, [True] * 3000) == 0.0


def test_a_sign_flip_test_finds_a_steady_shift_and_not_a_zero_one():
    shifted = np.arange(1, 31, dtype=float)

    assert stats.sign_flip(shifted, stats.generator("m")) < 0.001
    assert stats.sign_flip(np.zeros(30), stats.generator("m")) == 1.0


def test_the_same_metric_gets_the_same_numbers_every_time():
    differences = np.array([1.0, -0.5, 2.0, 0.0, 1.5] * 6)

    first = stats.sign_flip(differences, stats.generator("field.score"))
    second = stats.sign_flip(differences, stats.generator("field.score"))

    assert first == second


def test_a_label_permutation_test_finds_a_switch_of_labels():
    a = np.zeros(40, dtype=int)
    b = np.ones(40, dtype=int)

    assert stats.label_permutation(a, b, stats.generator("m")) < 0.001
    assert stats.label_permutation(a, a, stats.generator("m")) == 1.0


def test_the_distance_between_label_shares_runs_from_0_to_1():
    a = np.array([[0, 0, 1, 1]])

    assert stats.distribution_distance(a, a)[0] == 0.0
    assert stats.distribution_distance(a, np.array([[0, 1, 1, 1]]))[0] == 0.25
    assert stats.distribution_distance(np.array([[0, 0]]), np.array([[1, 1]]))[0] == 1.0


def test_a_bootstrap_interval_of_a_constant_change_is_that_change():
    assert stats.bootstrap_mean(np.full(25, 2.0), stats.generator("m")) == (2.0, 2.0)


def _exact_sign_flip(differences):
    """The p-value over all 2^m sign patterns of the non-zero differences."""
    nonzero = differences[differences != 0]
    signs = np.array(list(itertools.product([-1.0, 1.0], repeat=len(nonzero))))
    totals = np.abs(signs @ nonzero)
    return float((totals >= abs(differences.sum()) * (1 - 1e-9)).mean())


@pytest.mark.parametrize(
    "differences",
    [
        # Several sizes: each pair flips on its own.
        [3.0, 1.0, 1.0, 2.0, -1.0, 0.0, 0.0, 2.0, 1.0, -2.0, 1.0, 3.0, 0.0, 1.0],
        [1.0, -1.0, 1.0, 1.0, 0.5, 0.5, -0.5, 1.0, 0.0, 2.5, 1.0, 1.0],
        # One size in 18 pairs: they flip as one binomial count.
        [1.0] * 12 + [-1.0] * 6 + [0.0] * 3,
    ],
)
def test_a_sign_flip_p_value_is_the_exact_one_within_sampling_error(differences):
    values = np.array(differences)

    # 10,000 resamples: one standard error of a p-value is at most 0.005.
    assert stats.sign_flip(values, stats.generator("m")) == pytest.approx(
        _exact_sign_flip(values), abs=0.02
    )


def _exact_label_permutation(a, b):
    """The p-value over all 2^m swaps of the pairs whose labels differ."""
    moved = np.flatnonzero(a != b)
    k = int(max(a.max(), b.max())) + 1
    shifts = np.zeros((len(moved), k))
    shifts[np.arange(len(moved)), a[moved]] = 1
    shifts[np.arange(len(moved)), b[moved]] = -1
    signs = np.array(list(itertools.product([-1.0, 1.0], repeat=len(moved))))
    distances = np.abs(signs @ shifts).sum(axis=1) / (2 * len(a))
    observed = stats.distribution_distance(a[None, :], b[None, :])[0]
    return float((distances >= observed * (1 - 1e-9)).mean())


@pytest.mark.parametrize(
    ("a", "b"),
    [
        # Many couples of labels: each pair swaps on its own.
        (
            [0, 0, 0, 1, 1, 2, 2, 0, 1, 2, 0, 0, 1, 2, 0, 1, 1, 0, 2, 2],
            [1, 1, 2, 1, 2, 2, 0, 1, 1, 2, 1, 2, 1, 0, 0, 2, 1, 1, 2, 1],
        ),
        # One couple in 18 moved pairs: they swap as one binomial count.
        ([0] * 13 + [1] * 5 + [2] * 4, [1] * 13 + [0] * 5 + [2] * 4),
    ],
)
@pytest.mark.parametrize("dense_cells", [10**9, 0], ids=["dense", "label sums"])
def test_a_label_permutation_p_value_is_the_exact_one_within_sampling_error(
    a, b, dense_cells, monkeypatch
):
    monkeypatch.setattr(stats, "_DENSE_CELLS", dense_cells)
    left, right = np.array(a), np.array(b)

    assert stats.label_permutation(left, right, stats.generator("m")) == pytest.approx(
        _exact_label_permutation(left, right), abs=0.02
    )


@pytest.mark.parametrize(
    "values",
    [
        # Nine distinct values in 200: a multinomial count over them.
        np.random.default_rng(7).integers(-3, 6, size=200).astype(float),
        # 200 distinct values: picked one by one.
        np.random.default_rng(7).normal(1.0, 3.0, size=200),
    ],
)
def test_a_bootstrap_interval_matches_resampling_pair_by_pair(values):
    picks = np.random.default_rng(8).integers(0, 200, size=(20_000, 200))
    expected = np.percentile(values[picks].mean(axis=1), [2.5, 97.5])

    low, high = stats.bootstrap_mean(values, stats.generator("m"))

    assert (low, high) == pytest.approx(tuple(expected), abs=0.05)


def test_benjamini_hochberg_corrects_in_the_order_given():
    corrected = stats.benjamini_hochberg([0.01, 0.04, 0.03, 0.2])

    assert corrected == pytest.approx([0.04, 0.04 * 4 / 3, 0.04 * 4 / 3, 0.2])


@pytest.mark.parametrize("scale", [0.1, 2333.331, 123456.789])
def test_a_sign_flip_test_counts_ties_whatever_the_scale(scale):
    differences = np.array([1.0] * 11 + [-1.0] * 9)

    assert stats.sign_flip(differences * scale, stats.generator("m")) == stats.sign_flip(
        differences, stats.generator("m")
    )


def test_mcnemar_is_fast_and_exact_enough_for_a_large_run():
    half = 100_000
    balanced = stats.mcnemar([False] * half + [True] * half, [True] * half + [False] * half)
    lopsided = stats.mcnemar([False] * 50, [True] * 40 + [False] * 10)

    assert balanced == pytest.approx(1.0)
    assert lopsided == pytest.approx(2 / 2**40)


def test_holm_corrects_in_the_order_given_and_never_lowers_a_later_value():
    corrected = stats.holm([0.01, 0.04, 0.03, 0.2])

    # 0.03 x 3 = 0.09, and 0.04 x 2 = 0.08 rises to it: a later value never falls.
    assert corrected == pytest.approx([0.04, 0.09, 0.09, 0.2])
