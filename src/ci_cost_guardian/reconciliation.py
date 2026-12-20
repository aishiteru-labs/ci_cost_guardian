"""Decimal-only comparisons and rolling-origin evaluation for repository Actions compute."""

from datetime import date, timedelta
from decimal import Decimal as D

from .cost_models import validate_decimal

MIN_TEST_DAYS = 7
TRAIN_DAYS = 14


def compare(prediction, actual, *, currency="USD", actual_currency="USD", status="BILLED"):
    """Report signed difference and absolute percentage error. Zero has no denominator."""
    validate_decimal(prediction, "prediction")
    validate_decimal(actual, "actual")
    result = {
        "prediction": prediction,
        "official": actual,
        "difference": None,
        "error_percentage": None,
        "status": status,
        "reason": None,
    }
    if currency != actual_currency:
        return dict(result, status="UNAVAILABLE", reason="currency_mismatch")
    if status != "BILLED" or prediction is None or actual is None:
        return dict(
            result,
            status=status if status in ("STALE", "PARTIAL") else "UNAVAILABLE",
            reason="incomplete_pair",
        )
    diff = prediction - actual
    return dict(
        result,
        status="RECONCILED",
        difference=diff,
        error_percentage=abs(diff) / actual * 100 if actual else None,
        reason=None if actual else "zero_denominator",
    )


def mean(values):
    return sum(values, D(0)) / len(values) if values else None


def weekday(rows, target, field):
    """Same weekday in the previous four weeks. No test-day information."""
    sample = [
        r[field] for r in rows[-28:] if date.fromisoformat(r["date"]).weekday() == target.weekday()
    ]
    if len(sample) < 2 or None in sample:
        return None
    return mean(sample)


def predict(rows, target):
    """Use prior net/gross only when no explicit balances were applied."""
    cost = weekday(rows, target, "estimate")
    if cost is None:
        return None
    recent = rows[-28:]
    if all(
        r.get("gross") is not None and r["net_amount"] is not None and not r.get("balances")
        for r in recent
    ):
        gross = sum((r["gross"] for r in recent), D(0))
        net = sum((r["net_amount"] for r in recent), D(0))
        if gross and net <= gross:
            cost = cost * net / gross
    return cost


def backtest(rows, complete=True):
    """Test the exact weekday predictor against later, matching, positive net amounts."""
    tests = []
    reasons = []
    if not complete:
        reasons.append("incomplete_data")
    if len(rows) < TRAIN_DAYS + MIN_TEST_DAYS:
        reasons.append("short_history")
    for i, row in enumerate(rows):
        if i < TRAIN_DAYS:
            continue
        day = date.fromisoformat(row["date"])
        prior = rows[max(0, i - 28) : i]
        if any(
            date.fromisoformat(r["date"]) != day - timedelta(days=k)
            for k, r in enumerate(reversed(prior), 1)
        ):
            reasons.append("calendar_gap")
            continue
        prediction = predict(prior, day)
        result = compare(prediction, row["net_amount"])
        if result["reason"]:
            reasons.append(result["reason"])
        tests.append(dict(result, date=row["date"]))
    errors = [row["error_percentage"] for row in tests if row["error_percentage"] is not None]
    mape = mean(errors)
    if len(errors) < MIN_TEST_DAYS:
        reasons.append("few_comparable_days")
    confidence = "low"
    if not reasons and mape is not None:
        confidence = "high" if mape <= 10 else "medium" if mape <= 20 else "low"
    if mape is not None and mape > 10:
        reasons.append("above_target")
    return {
        "mape": mape,
        "confidence": confidence,
        "days_analyzed": len(rows),
        "days_tested": len(errors),
        "uncertainties": list(dict.fromkeys(reasons)),
        "backtest": tests,
    }


def seasonal(rows, first, horizon=30):
    """Project each weekday separately and keep distinct storage and compute scopes."""
    days = [first + timedelta(days=n) for n in range(horizon)]

    def total(values):
        return None if None in values else sum(values, D(0))

    forecast = {
        f"projected_{field}": total([weekday(rows, d, field) for d in days])
        for field in ("minutes", "storage", "artifacts", "cache", "failed_minutes", "retry_minutes")
    }
    compute = total([predict(rows, d) for d in days])
    storage = forecast["projected_storage"]
    forecast.update(projected_compute=compute, projected_total=total([compute, storage]))
    return forecast
