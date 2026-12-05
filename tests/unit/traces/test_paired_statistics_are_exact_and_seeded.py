"""The paired tests give known values and the same numbers on every run."""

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
    differences = np.full(25, 2.0)

    assert stats.bootstrap(
        25, lambda rows: differences[rows].mean(axis=1), stats.generator("m")
    ) == (
        2.0,
        2.0,
    )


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
