"""Scheduling is where the claim against the fixed T+3 cron lives, so the
schedules must actually do what their rationales say."""
from datetime import datetime

import pytest

from recovery_desk import timing


FAILED_LATE = datetime(2026, 8, 20, 21, 30)     # 21:30, inside no quiet window
FAILED_NIGHT = datetime(2026, 8, 20, 23, 40)    # inside quiet hours


def test_hard_decline_is_never_scheduled():
    assert timing.schedule("HARD_DECLINE", FAILED_LATE) == []


def test_issuer_transient_retries_within_the_hour():
    plan = timing.schedule("ISSUER_TRANSIENT", FAILED_LATE)
    first = plan[0][0]
    assert (first - FAILED_LATE).total_seconds() < 3600, \
        "a bank blip clears in minutes; waiting a day wastes the window"


def test_fixed_baseline_is_exactly_t1_t2_t3():
    plan = timing.schedule("ANY", FAILED_LATE, adaptive=False)
    offsets = [round((w - FAILED_LATE).total_seconds() / 3600) for w, _ in plan]
    assert offsets == [24, 48, 72]


def test_insufficient_funds_waits_for_a_refresh_day():
    plan = timing.schedule("CUSTOMER_FIXABLE", FAILED_LATE,
                           reason_text="insufficient funds in the account")
    later = [w for w, _ in plan][1:]
    assert all(w.day in timing.SALARY_DAYS for w in later), \
        "retrying into an empty account is three attempts at nothing"


def test_auth_failure_does_not_wait_for_payday():
    plan = timing.schedule("CUSTOMER_FIXABLE", FAILED_LATE,
                           reason_text="incorrect OTP entered")
    assert (plan[0][0] - FAILED_LATE).total_seconds() < 3 * 3600


def test_customer_visible_attempts_never_land_in_quiet_hours():
    for cause, reason in [("ISSUER_TRANSIENT", ""), ("MANDATE_LIMIT", ""),
                          ("CUSTOMER_FIXABLE", "incorrect OTP")]:
        plan = timing.schedule(cause, FAILED_NIGHT, customer_visible=True,
                               reason_text=reason)
        for when, _ in plan:
            start, end = timing.QUIET_HOURS
            assert not (when.hour >= start or when.hour < end), \
                f"{cause} scheduled a customer-visible attempt at {when}"


def test_silent_retries_may_run_during_quiet_hours():
    plan = timing.schedule("ISSUER_TRANSIENT", FAILED_NIGHT,
                           customer_visible=False)
    assert any(w.hour >= 22 or w.hour < 8 for w, _ in plan), \
        "a background authorisation at 02:00 disturbs nobody"


def test_morning_rationales_actually_land_in_the_morning():
    """Guards against schedules whose stated reason contradicts their clock."""
    for cause, reason in [("MANDATE_LIMIT", ""), ("CUSTOMER_FIXABLE", "insufficient funds")]:
        for when, why in timing.schedule(cause, FAILED_LATE, reason_text=reason):
            if "morning" in why or "payday" in why or "refresh" in why:
                assert 8 <= when.hour <= 12, f"{why!r} scheduled at {when.hour}:00"


def test_schedule_is_deterministic():
    a = timing.schedule("ISSUER_TRANSIENT", FAILED_LATE)
    b = timing.schedule("ISSUER_TRANSIENT", FAILED_LATE)
    assert a == b


def test_next_salary_day_is_strictly_in_the_future():
    d = datetime(2026, 8, 1, 14, 0)
    assert timing.next_salary_day(d) > d
    assert timing.next_salary_day(d, 2) > timing.next_salary_day(d, 1)
