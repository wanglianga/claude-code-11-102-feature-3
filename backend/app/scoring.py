"""Exact scoring helpers.

All arithmetic uses ``Decimal`` values derived from rubric data; binary floats
never touch a score.  The publication step sums every point's exact score first
and rounds exactly once using the approved rule for non-negative totals:

* fractional part < 0.5  -> round down
* fractional part >= 0.5 -> round up

This is deliberately *not* Python's default ``ROUND_HALF_EVEN`` (banker's
rounding) and never per-point rounding.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

DIFF_THRESHOLD = Decimal("2")
ZERO = Decimal("0")
HALF = Decimal("0.5")
TWO_PLACES = Decimal("0.01")


class ScoreValidationError(ValueError):
    pass


def to_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        result = value
    else:
        try:
            result = Decimal(str(value))
        except (InvalidOperation, TypeError) as exc:
            raise ScoreValidationError("分数格式无效") from exc
    if not result.is_finite():
        raise ScoreValidationError("分数格式无效")
    return result


def normalize_score(value: object, places: str = "0.0001") -> Decimal:
    """Quantize a value for storage without introducing binary noise."""
    return to_decimal(value).quantize(Decimal(places))


def is_step_multiple(score: Decimal, step: Decimal) -> bool:
    if step <= ZERO:
        return False
    return (score % step) == ZERO


def mean_exact(a: Decimal, b: Decimal) -> Decimal:
    return (a + b) / 2


def score_diff(a: Decimal, b: Decimal) -> Decimal:
    return abs(a - b)


def round_half_up_nonnegative(total: Decimal) -> int:
    """Round a non-negative total once, half away from zero (>=.5 rounds up)."""
    value = to_decimal(total)
    if value < ZERO:
        raise ScoreValidationError("总分不能为负")
    whole = int(value)
    fraction = value - whole
    return whole + 1 if fraction >= HALF else whole


def exact_total(scores: list[Decimal]) -> Decimal:
    total = sum((to_decimal(s) for s in scores), ZERO)
    return total.quantize(Decimal("0.0001"))


def fmt_decimal(value: Decimal | None, places: int = 2) -> str | None:
    if value is None:
        return None
    quant = Decimal(1).scaleb(-places)
    return str(to_decimal(value).quantize(quant))


def fmt_exact_total(value: Decimal | None) -> str | None:
    """Totals are shown with two decimals so 10.50 stays visibly exact."""
    return fmt_decimal(value, 2)


def validate_reviewer_score(
    raw_score: object,
    *,
    max_score: Decimal,
    step: Decimal,
    require_step: bool = True,
) -> Decimal:
    score = to_decimal(raw_score)
    if score < ZERO:
        raise ScoreValidationError("分数不能为负")
    if score > max_score:
        raise ScoreValidationError(f"分数不能超过该点评分上限 {fmt_decimal(max_score, 2)}")
    if score != score.quantize(TWO_PLACES):
        raise ScoreValidationError("分数最多保留两位小数")
    if require_step and not is_step_multiple(score, step):
        raise ScoreValidationError(f"分数必须按 {fmt_decimal(step, 2)} 分步长给分")
    return score


def validate_adjudication_score(raw_score: object, *, max_score: Decimal) -> Decimal:
    """Adjudication must fall inside the point's rubric range.

    Per the specification the step rule is a submission-time constraint for
    original reviewer scores, so adjudication only enforces the range (and a
    two-decimal precision cap to keep arithmetic exact).
    """
    score = to_decimal(raw_score)
    if score < ZERO:
        raise ScoreValidationError("裁定分数不能为负")
    if score > max_score:
        raise ScoreValidationError(f"裁定必须在该点评分范围 0 至 {fmt_decimal(max_score, 2)} 内")
    if score != score.quantize(TWO_PLACES):
        raise ScoreValidationError("裁定分数最多保留两位小数")
    return score
