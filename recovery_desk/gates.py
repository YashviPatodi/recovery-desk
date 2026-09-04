"""Policy gates and stopping rules.

Every action is evaluated against every gate before it can fire, and the
evaluation is written to the ledger whether it passes or blocks. Blocked
actions are evidence that the constraints are real, so they are reported as a
headline figure rather than swallowed.

Ordering matters: cheap deterministic checks first, and the stopping rules
before the courtesy rules, so a blocked reason reads as the most fundamental
one that applied.
"""
from __future__ import annotations
from datetime import datetime, timedelta

from .config import (CONTACT_ACTIONS, MAX_ATTEMPTS_PER_PAYMENT,
                     MAX_CONTACTS_PER_CUSTOMER_WEEK,
                     MERCHANT_DAILY_CONTACT_CAP, NONE, QUIET_HOURS)

# Actions a human actually experiences. A background authorisation retry is
# not one of them, which is why the opt-out and quiet-hours rules apply here
# and not to every action.
CUSTOMER_VISIBLE = CONTACT_ACTIONS | {"HUMAN_ESCALATE"}


class GateResult:
    __slots__ = ("allowed", "reason", "checks")

    def __init__(self, allowed: bool, reason: str | None, checks: list[dict]):
        self.allowed = allowed
        self.reason = reason
        self.checks = checks

    def to_json(self) -> dict:
        return {"allowed": self.allowed, "reason": self.reason,
                "checks": self.checks}


def _c(name: str, passed: bool, detail: str = "") -> dict:
    return {"gate": name, "passed": passed, "detail": detail}


def evaluate(*, action: str, payment: dict, cause_pred: str,
             contacts_in_window: int, merchant_contacts_today: int,
             send_hour: int) -> GateResult:
    checks: list[dict] = []

    if action == NONE:
        checks.append(_c("noop", True, "no action, no gate applies"))
        return GateResult(True, None, checks)

    # ---- stopping rules ------------------------------------------------
    # Opting out means "do not contact me". It does not mean "do not process
    # the payment I already authorised", so it gates the actions that reach a
    # human and leaves a silent background retry alone.
    #
    # This distinction was caught by the Decision Explorer: setting the
    # opt-out flag greyed out a silent retry, which would have been wrong both
    # commercially and in what it implies the consent covers.
    if action in CUSTOMER_VISIBLE:
        ok = payment["opted_out"] == 0
        checks.append(_c("opt_out", ok,
                         "customer opted out of being contacted" if not ok else ""))
        if not ok:
            return GateResult(False, "opted_out", checks)
    else:
        checks.append(_c("opt_out", True,
                         "not applicable: this action does not contact anyone"))

    ok = cause_pred != "HARD_DECLINE"
    checks.append(_c("hard_decline_stop", ok,
                     "cause is terminal, further attempts cost money for nothing"
                     if not ok else ""))
    if not ok:
        return GateResult(False, "hard_decline", checks)

    ok = payment["attempt_no"] <= MAX_ATTEMPTS_PER_PAYMENT
    checks.append(_c("max_attempts", ok,
                     f"attempt {payment['attempt_no']} > {MAX_ATTEMPTS_PER_PAYMENT}"
                     if not ok else ""))
    if not ok:
        return GateResult(False, "max_attempts", checks)

    # ---- courtesy / compliance rules -----------------------------------
    if action in CONTACT_ACTIONS:
        ok = contacts_in_window < MAX_CONTACTS_PER_CUSTOMER_WEEK
        checks.append(_c("contact_frequency", ok,
                         f"{contacts_in_window} contacts in window, cap is "
                         f"{MAX_CONTACTS_PER_CUSTOMER_WEEK}" if not ok else ""))
        if not ok:
            return GateResult(False, "contact_cap", checks)

        # `send_hour` is the hour the attempt is SCHEDULED to fire, not the
        # hour the payment failed. `timing.schedule` defers customer-visible
        # attempts out of quiet hours already, so this gate is a backstop that
        # catches a scheduling mistake rather than the primary mechanism -- and
        # a firing here means the scheduler has a bug, which is why it is
        # logged loudly instead of silently deferred a second time.
        start, end = QUIET_HOURS
        quiet = send_hour >= start or send_hour < end
        checks.append(_c("quiet_hours", not quiet,
                         f"scheduled {send_hour:02d}:00 falls inside "
                         f"{start:02d}:00-{end:02d}:00" if quiet else ""))
        if quiet:
            return GateResult(False, "quiet_hours", checks)

        ok = merchant_contacts_today < MERCHANT_DAILY_CONTACT_CAP
        checks.append(_c("merchant_daily_cap", ok,
                         f"merchant already sent {merchant_contacts_today} today"
                         if not ok else ""))
        if not ok:
            return GateResult(False, "merchant_cap", checks)

    return GateResult(True, None, checks)


def contacts_in_window(con, customer_id: str, as_of: datetime, days: int,
                       run_id: str | None = None) -> int:
    """Contacts to this customer inside the fatigue window.

    Scoped to `run_id` when one is given. Each run is an independent replay of
    the same batch, so contacts written by a previous run must not leak into
    this one -- without the scope, running twice with the same seed produces
    different decisions and the reproducibility claim in the README is false.
    In production the equivalent lookup would be unscoped and read a real
    rolling contact history; the scope here is what makes an experiment an
    experiment.
    """
    since = (as_of - timedelta(days=days)).isoformat(timespec="seconds")
    if run_id is None:
        r = con.execute(
            "SELECT COUNT(*) n FROM contacts WHERE customer_id=? AND ts>=?",
            (customer_id, since)).fetchone()
    else:
        r = con.execute(
            "SELECT COUNT(*) n FROM contacts WHERE customer_id=? AND ts>=?"
            " AND run_id=?", (customer_id, since, run_id)).fetchone()
    return int(r["n"])


def merchant_contacts_today(con, merchant_id: str, day: str,
                            run_id: str | None = None) -> int:
    if run_id is None:
        r = con.execute(
            "SELECT COUNT(*) n FROM contacts WHERE merchant_id=? AND substr(ts,1,10)=?",
            (merchant_id, day)).fetchone()
    else:
        r = con.execute(
            "SELECT COUNT(*) n FROM contacts WHERE merchant_id=? AND"
            " substr(ts,1,10)=? AND run_id=?",
            (merchant_id, day, run_id)).fetchone()
    return int(r["n"])
