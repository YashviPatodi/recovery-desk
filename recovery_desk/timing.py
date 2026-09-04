"""Cause-conditional retry scheduling.

Razorpay's documented subscription retry policy is a fixed cron:

    "In a T+3 days cycle, we will retry the payment thrice. That is, once
     every day for 3 days, excluding the date of the charge."
    -- razorpay.com/docs/payments/subscriptions/payment-retries/

The count, the interval and the timing are all fixed, and merchants cannot
configure them. Stripe runs an adaptive model on the same problem (Smart
Retries: time-dependent signals, 8 attempts over 2 weeks by default,
per-segment policies).

The observation this module acts on: WHEN to retry is a function of WHY it
failed, and a single schedule cannot serve two causes with different physics.

  * Issuer downtime is a MINUTES problem. The bank is back in twenty minutes.
    Waiting a full day wastes the window and lands on a customer who has
    already bought elsewhere.

  * Insufficient funds is a CALENDAR problem. Nothing changes until money
    arrives. Retrying at T+1 and T+2 is three attempts into an empty account;
    the attempt that matters is the one after payday.

Both get the same T+3 cron today. This module gives each its own schedule and
`compare_schedules` quantifies the difference against the fixed baseline.

Nothing here claims Razorpay's choice is wrong for reasons they'd recognise --
a fixed schedule is far cheaper to operate and reason about. The claim is
narrower: it leaves measurable money on the table, and here is how much.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timedelta

from .config import QUIET_HOURS

# Typical Indian salary credit days. Balance-limited failures are far more
# likely to clear just after these, which is the entire basis of the
# CUSTOMER_FIXABLE_FUNDS schedule below.
SALARY_DAYS = (1, 2, 7, 30, 31)


@dataclass(frozen=True)
class Attempt:
    """One scheduled attempt.

    Three kinds, because "when" means three different things depending on the
    cause:

      RELATIVE  a fixed offset from the failure. Right for issuer blips,
                where the clock that matters is the acquirer's recovery time.
      CLOCK     the next occurrence of a wall-clock hour, no sooner than
                `min_delay_hours`. Right for anything a human must act on --
                "next morning" has to actually land in the morning.
      REFRESH   the next likely balance-refresh date. Right for insufficient
                funds, where no amount of waiting helps until money arrives.
    """
    kind: str                      # 'relative' | 'clock' | 'refresh'
    rationale: str
    offset_hours: float = 0.0      # relative
    anchor_hour: int = 10          # clock
    min_delay_hours: float = 0.0   # clock
    refresh_index: int = 1         # refresh: 1 = next payday, 2 = the one after


def rel(h: float, why: str) -> Attempt:
    return Attempt("relative", why, offset_hours=h)


def clock(hour: int, min_delay: float, why: str) -> Attempt:
    return Attempt("clock", why, anchor_hour=hour, min_delay_hours=min_delay)


def refresh(index: int, why: str) -> Attempt:
    return Attempt("refresh", why, refresh_index=index)


# Adaptive schedules by cause.
ADAPTIVE: dict[str, list[Attempt]] = {
    "ISSUER_TRANSIENT": [
        rel(0.33, "bank/gateway blips clear in minutes; catch the window"),
        rel(2.0, "second pass once the acquirer has recovered"),
        clock(10, 8, "final pass next business morning"),
    ],
    "CUSTOMER_FIXABLE_FUNDS": [
        clock(10, 8, "one cheap attempt next morning in case funds arrived"),
        refresh(1, "align to the next likely balance refresh (payday)"),
        refresh(2, "one attempt after the following refresh, then stop"),
    ],
    "CUSTOMER_FIXABLE": [
        rel(1.5, "auth failures are often a mistyped OTP; retry soon"),
        clock(10, 8, "next morning, when the customer is available"),
        clock(10, 60, "final attempt on day three before giving up"),
    ],
    "METHOD_MISMATCH": [
        rel(0.1, "no point waiting: the method cannot work, switch rails"),
    ],
    "MANDATE_LIMIT": [
        clock(10, 8, "mandate needs human re-authorisation; ask in the morning"),
        clock(10, 90, "single reminder four days later, then stop"),
    ],
    "HARD_DECLINE": [],
}

# The baseline we are measured against: Razorpay's documented T+3 cron.
FIXED_T3 = [rel(24.0, "T+1 fixed"), rel(48.0, "T+2 fixed"), rel(72.0, "T+3 fixed")]


def _is_quiet(dt: datetime) -> bool:
    start, end = QUIET_HOURS
    return dt.hour >= start or dt.hour < end


def _defer_past_quiet(dt: datetime) -> datetime:
    """Push a customer-visible attempt out of quiet hours. Silent retries are
    exempt -- nobody is disturbed by a background authorisation at 02:00 --
    so the caller decides whether this applies."""
    if not _is_quiet(dt):
        return dt
    _, end = QUIET_HOURS
    nxt = dt.replace(hour=end, minute=0, second=0, microsecond=0)
    if nxt <= dt:
        nxt += timedelta(days=1)
    return nxt


def next_salary_day(after: datetime, index: int = 1) -> datetime:
    """The `index`-th plausible balance-refresh date strictly after `after`,
    at 10:00 local."""
    d, found = after, 0
    for _ in range(90):
        d = d + timedelta(days=1)
        if d.day in SALARY_DAYS:
            found += 1
            if found >= index:
                return d.replace(hour=10, minute=0, second=0, microsecond=0)
    return (after + timedelta(days=30 * index)).replace(
        hour=10, minute=0, second=0, microsecond=0)


def _resolve(a: Attempt, failed_at: datetime) -> datetime:
    if a.kind == "relative":
        return failed_at + timedelta(hours=a.offset_hours)
    if a.kind == "refresh":
        return next_salary_day(failed_at, a.refresh_index)
    if a.kind == "clock":
        earliest = failed_at + timedelta(hours=a.min_delay_hours)
        when = earliest.replace(hour=a.anchor_hour, minute=0, second=0,
                                microsecond=0)
        if when < earliest:
            when += timedelta(days=1)
        return when
    raise ValueError(f"unknown attempt kind {a.kind!r}")


def _is_funds(reason_text: str) -> bool:
    r = (reason_text or "").lower()
    return "insufficient" in r or "low balance" in r


def schedule_key(cause: str, reason_text: str = "") -> str:
    """Which schedule applies. Split out so the runner and the report agree."""
    if cause == "CUSTOMER_FIXABLE" and _is_funds(reason_text):
        return "CUSTOMER_FIXABLE_FUNDS"
    return cause


def schedule(cause: str, failed_at: datetime, *, adaptive: bool = True,
             customer_visible: bool = False,
             reason_text: str = "") -> list[tuple[datetime, str]]:
    """Return [(when, rationale)] for this failure.

    `customer_visible` marks attempts that reach a human -- a message or a
    re-auth prompt -- rather than a silent retry, so quiet hours apply.
    """
    plan = FIXED_T3 if not adaptive else ADAPTIVE.get(
        schedule_key(cause, reason_text), [])
    out: list[tuple[datetime, str]] = []
    for a in plan:
        when = _resolve(a, failed_at)
        if customer_visible:
            when = _defer_past_quiet(when)
        out.append((when, a.rationale))
    return out


# ------------------------------------------------------------- comparison
def compare_schedules(cause: str, failed_at: datetime,
                      reason_text: str = "") -> dict:
    """Side-by-side for the report and the pitch video."""
    adap = schedule(cause, failed_at, adaptive=True, reason_text=reason_text)
    fixed = schedule(cause, failed_at, adaptive=False, reason_text=reason_text)
    return {
        "cause": cause,
        "adaptive": [{"at": w.isoformat(timespec="minutes"), "why": r}
                     for w, r in adap],
        "fixed_t3": [{"at": w.isoformat(timespec="minutes"), "why": r}
                     for w, r in fixed],
        "n_attempts_adaptive": len(adap),
        "n_attempts_fixed": len(fixed),
        "first_attempt_delta_hours": round(
            ((adap[0][0] - fixed[0][0]).total_seconds() / 3600) if adap else 0.0, 2),
    }
