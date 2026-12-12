"""Salary normalisation: everything ends up as an annual figure in one currency.

Real postings mix periods ("£14.50" is hourly, "₹45,000" is usually monthly, "$95,000" is
annual) and Adzuna does not say which. The period is inferred from the amount using
per-currency thresholds, unless the description states it explicitly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from scout.models import Period, Posting, SalaryMention

PERIOD_TO_YEAR: dict[str, float] = {"hour": 2080, "day": 260, "week": 52, "month": 12, "year": 1}

# Upper bounds (hour_max, day_max, month_max) in local currency. An amount below hour_max
# is read as hourly, below day_max as daily, below month_max as monthly, else annual.
PERIOD_THRESHOLDS: dict[str, tuple[float, float, float]] = {
    "USD": (200, 1500, 10000),
    "GBP": (150, 1000, 8000),
    "EUR": (150, 1000, 8000),
    "CAD": (200, 1500, 10000),
    "AUD": (200, 1500, 10000),
    "NZD": (200, 1500, 10000),
    "SGD": (200, 1500, 12000),
    "CHF": (250, 2000, 12000),
    "INR": (2000, 10000, 100000),
    "BRL": (300, 2000, 30000),
    "MXN": (1000, 5000, 80000),
    "PLN": (300, 2000, 25000),
    "ZAR": (1000, 5000, 60000),
}

# Approximate USD value of one unit of each currency. Fixed on purpose (no extra API,
# reproducible runs) and only used when the user asks for a currency other than the
# market's own; the brief then says the conversion is approximate.
APPROX_USD_PER_UNIT: dict[str, float] = {
    "USD": 1.0, "GBP": 1.27, "EUR": 1.08, "CAD": 0.73, "AUD": 0.66, "NZD": 0.60,
    "SGD": 0.74, "CHF": 1.13, "INR": 0.012, "BRL": 0.18, "MXN": 0.055, "PLN": 0.25, "ZAR": 0.054,
}

MAX_RANGE_RATIO = 5.0  # a "range" wider than 5x is treated as inconsistent data


def infer_period(amount: float, currency: str) -> Period:
    hour_max, day_max, month_max = PERIOD_THRESHOLDS.get(currency, PERIOD_THRESHOLDS["USD"])
    if amount < hour_max:
        return "hour"
    if amount < day_max:
        return "day"
    if amount < month_max:
        return "month"
    return "year"


def convert_currency(amount: float, src: str, dst: str) -> Optional[float]:
    if src == dst:
        return amount
    a, b = APPROX_USD_PER_UNIT.get(src), APPROX_USD_PER_UNIT.get(dst)
    if a is None or b is None:
        return None
    return amount * a / b


@dataclass
class NormalisedSalary:
    posting_id: str
    annual: float
    currency: str
    source: str          # "api" or "text"
    period: str          # period the raw amount was read as
    period_converted: bool
    fx_converted: bool


def normalise_salary(
    posting: Posting,
    text_mention: Optional[SalaryMention],
    local_currency: str,
    target_currency: str,
) -> tuple[Optional[NormalisedSalary], str]:
    """Return (normalised salary or None, reason code)."""
    lo = hi = None
    source, currency, period = "api", local_currency, None

    if not posting.salary_is_predicted and (posting.salary_min or posting.salary_max):
        lo, hi = posting.salary_min, posting.salary_max
    elif text_mention and (text_mention.min or text_mention.max):
        lo, hi = text_mention.min, text_mention.max
        source = "text"
        currency = (text_mention.currency or local_currency).upper()
        period = text_mention.period
    elif posting.salary_is_predicted:
        return None, "predicted"
    else:
        return None, "missing"

    lo = lo or hi
    hi = hi or lo
    if not lo or lo <= 0:
        return None, "missing"
    if hi < lo:
        lo, hi = hi, lo
    if hi / lo > MAX_RANGE_RATIO:
        return None, "inconsistent"

    mid = (lo + hi) / 2
    period = period or infer_period(mid, currency)
    annual = mid * PERIOD_TO_YEAR[period]

    converted = convert_currency(annual, currency, target_currency)
    if converted is None:
        return None, "unknown_currency"

    usd = convert_currency(annual, currency, "USD") or annual
    if not (1_000 <= usd <= 2_000_000):  # implausible after normalisation
        return None, "implausible"

    return (
        NormalisedSalary(
            posting_id=posting.id,
            annual=converted,
            currency=target_currency,
            source=source,
            period=period,
            period_converted=period != "year",
            fx_converted=currency != target_currency,
        ),
        "ok",
    )


def percentile(sorted_values: list[float], q: float) -> Optional[float]:
    """Linear-interpolated percentile, q in [0, 1]."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def round_pay(value: float) -> float:
    """Round to 3 significant figures: 1,234,567 -> 1,230,000; 87,450 -> 87,500."""
    if value <= 0:
        return value
    digits = int(math.floor(math.log10(value))) + 1
    step = 10 ** max(digits - 3, 0)
    return math.floor(value / step + 0.5) * step  # half-up, not banker's rounding


def fmt_money(value: Optional[float], currency: str) -> str:
    if value is None:
        return "n/a"
    return f"{currency} {round_pay(value):,.0f}"
