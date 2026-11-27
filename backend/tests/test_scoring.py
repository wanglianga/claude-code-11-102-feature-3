from decimal import Decimal

import pytest

from app.scoring import (
    ScoreValidationError,
    exact_total,
    is_step_multiple,
    mean_exact,
    round_half_up_nonnegative,
    validate_adjudication_score,
    validate_reviewer_score,
)


def test_mean_of_4_5_and_6_is_exactly_5_25():
    assert mean_exact(Decimal("4.5"), Decimal("6")) == Decimal("5.25")
    # not pre-rounded to 5.5/5.0 or 5
    assert str(Decimal("4.5") + Decimal("6")) == "10.5"


def test_half_step_scores_validate():
    assert validate_reviewer_score(Decimal("4.5"), max_score=Decimal("10"), step=Decimal("0.5")) == Decimal("4.5")
    assert validate_reviewer_score(Decimal("6"), max_score=Decimal("10"), step=Decimal("0.5")) == Decimal("6")


def test_step_violation_rejected():
    with pytest.raises(ScoreValidationError):
        validate_reviewer_score(Decimal("4.3"), max_score=Decimal("10"), step=Decimal("1"))
    with pytest.raises(ScoreValidationError):
        validate_reviewer_score(Decimal("4.25"), max_score=Decimal("10"), step=Decimal("0.5"))


def test_score_above_rubric_max_rejected():
    with pytest.raises(ScoreValidationError):
        validate_reviewer_score(Decimal("11"), max_score=Decimal("10"), step=Decimal("1"))


def test_publication_rounding_single_pass_half_up():
    # two points of 5.25 each -> 10.50 -> 11
    assert round_half_up_nonnegative(Decimal("10.50")) == 11
    # 10.25 -> 10, 10.75 -> 11
    assert round_half_up_nonnegative(Decimal("10.25")) == 10
    assert round_half_up_nonnegative(Decimal("10.75")) == 11
    # explicit non-banker check: 10.5 round-half-even would give 10
    assert round_half_up_nonnegative(Decimal("10.5")) == 11
    assert round_half_up_nonnegative(Decimal("10.4999")) == 10


def test_sum_then_round_never_per_point():
    # If per-point rounding were applied to 5.25 each, we'd get 5 + 5 = 10,
    # then 10. The correct answer is 11 because the sum is taken first.
    assert round_half_up_nonnegative(exact_total([Decimal("5.25"), Decimal("5.25")])) == 11


def test_adjudication_must_be_in_range():
    assert validate_adjudication_score(Decimal("3"), max_score=Decimal("10")) == Decimal("3")
    with pytest.raises(ScoreValidationError):
        validate_adjudication_score(Decimal("10.5"), max_score=Decimal("10"))
    with pytest.raises(ScoreValidationError):
        validate_adjudication_score(Decimal("-1"), max_score=Decimal("10"))
