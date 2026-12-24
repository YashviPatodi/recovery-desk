"""Outcome simulator: the world's response to what the agent did.

This is the only module permitted to read ground_truth. It is deliberately
NOT importable from the decision path -- `runner` calls it strictly after a
decision has been committed to the ledger.

Recovery probability for one attempt:

    p = clip( organic_p
              + uplift(cause, action)
                * fatigue_decay ^ prior_contacts
                * timing_multiplier(cause, when) )

The timing term is what makes the schedule comparison meaningful. Without it,
retrying at T+1 and retrying twenty minutes later are worth the same, and the
whole argument against a fixed cron collapses into an assertion.

The three timing physics modelled, and why:

  ISSUER_TRANSIENT  decays fast. An acquirer outage resolves in minutes to
                    hours; a day later the window is gone and the customer
                    has usually bought elsewhere.
  ..._FUNDS         a step function, not a decay. Nothing changes until money
                    arrives, then almost everything does. Retrying into an
                    empty account is worth ~15% of retrying after payday.
  everything else   mild decay: intent fades, but there is no hard gate.

These curves are ASSUMPTIONS. They are stated here, in one place, so they can
be argued with -- and `--no-timing` disables the whole term so the effect of
believing them can be measured.
"""
from __future__ import annotations
import math
import random
from datetime import datetime

from .config import (FATIGUE_DECAY, NONE, RETRY_SAME_RAIL, SUGGEST_ALT_METHOD,
                     LINK_WHATSAPP, LINK_EMAIL, LINK_SMS, MANDATE_REAUTH,
                     HUMAN_ESCALATE)
from .timing import SALARY_DAYS, schedule_key

# Additive uplift on the probability of recovery, by (true cause, action),
# at ideal timing. Reads as: retrying a transient issuer failure works well;
# sending a payment link to someone whose card was reported stolen does
# nothing at all.
UPLIFT = {
    "ISSUER_TRANSIENT": {
        RETRY_SAME_RAIL: 0.34, SUGGEST_ALT_METHOD: 0.19, LINK_WHATSAPP: 0.21,
        LINK_EMAIL: 0.08, LINK_SMS: 0.13, MANDATE_REAUTH: 0.02,
        HUMAN_ESCALATE: 0.26,
    },
    "CUSTOMER_FIXABLE": {
        RETRY_SAME_RAIL: 0.05, SUGGEST_ALT_METHOD: 0.14, LINK_WHATSAPP: 0.29,
        LINK_EMAIL: 0.11, LINK_SMS: 0.17, MANDATE_REAUTH: 0.03,
        HUMAN_ESCALATE: 0.24,
    },
    "METHOD_MISMATCH": {
        RETRY_SAME_RAIL: 0.01, SUGGEST_ALT_METHOD: 0.33, LINK_WHATSAPP: 0.18,
        LINK_EMAIL: 0.07, LINK_SMS: 0.10, MANDATE_REAUTH: 0.02,
        HUMAN_ESCALATE: 0.20,
    },
    "MANDATE_LIMIT": {
        RETRY_SAME_RAIL: 0.02, SUGGEST_ALT_METHOD: 0.06, LINK_WHATSAPP: 0.15,
        LINK_EMAIL: 0.06, LINK_SMS: 0.09, MANDATE_REAUTH: 0.31,
        HUMAN_ESCALATE: 0.18,
    },
    "HARD_DECLINE": {},   # nothing works. by construction.
}

# e-folding time in hours for the causes that decay.
DECAY_HOURS = {
    "ISSUER_TRANSIENT": 8.0,
    "CUSTOMER_FIXABLE": 48.0,
    "METHOD_MISMATCH": 240.0,
    "MANDATE_LIMIT": 120.0,
}

# What an attempt into an unfunded account is worth, relative to one after
# the balance refreshes.
FUNDS_BEFORE_REFRESH = 0.15
REFRESH_GRACE_HOURS = 48.0


def _hours_since_refresh(when: datetime) -> float | None:
    """Hours since the most recent plausible salary-credit day, or None if
    that day has not happened yet in this window."""
    if when.day in SALARY_DAYS:
        return float(when.hour)
    for back in range(1, 8):
        d = when.day - back
        if d in SALARY_DAYS:
            return back * 24.0 + when.hour
    return None


def timing_multiplier(cause: str, when: datetime, failed_at: datetime,
                      reason_text: str = "") -> float:
    """How much of an action's ideal uplift survives, given WHEN it happens."""
    hours = max(0.0, (when - failed_at).total_seconds() / 3600.0)

    if schedule_key(cause, reason_text) == "CUSTOMER_FIXABLE_FUNDS":
        since = _hours_since_refresh(when)
        if since is not None and since <= REFRESH_GRACE_HOURS:
            return 1.0
        # a little decay on top, so chasing forever is still not free
        return FUNDS_BEFORE_REFRESH * math.exp(-hours / 336.0)

    tau = DECAY_HOURS.get(cause, 72.0)
    return math.exp(-hours / tau)


def realise(rng: random.Random, true_cause: str, organic_p: float,
            action: str, prior_contacts: int, *,
            when: datetime | None = None, failed_at: datetime | None = None,
            reason_text: str = "", use_timing: bool = True) -> tuple[bool, float]:
    """One attempt. Returns (recovered, p_used)."""
    if action == NONE:
        p = organic_p
    else:
        up = UPLIFT.get(true_cause, {}).get(action, 0.0)
        mult = 1.0
        if use_timing and when is not None and failed_at is not None:
            mult = timing_multiplier(true_cause, when, failed_at, reason_text)
        p = organic_p + up * (FATIGUE_DECAY ** max(0, prior_contacts)) * mult
    p = min(0.97, max(0.0, p))
    return (rng.random() < p), p


def attempt_odds(true_cause: str, action: str, contacts_before: int,
                 when: datetime, failed_at: datetime, reason_text: str = "",
                 use_timing: bool = True) -> float:
    """P(this one attempt brings the payment back), on top of organic recovery."""
    mult = timing_multiplier(true_cause, when, failed_at, reason_text) \
        if use_timing else 1.0
    p = (UPLIFT.get(true_cause, {}).get(action, 0.0)
         * (FATIGUE_DECAY ** max(0, contacts_before)) * mult)
    return min(0.97, max(0.0, p))


def comes_back_alone(rng: random.Random, organic_p: float) -> bool:
    """The counterfactual draw, made once per payment."""
    return rng.random() < min(0.97, max(0.0, organic_p))


def realise_sequence(rng: random.Random, true_cause: str, organic_p: float,
                     action: str, prior_contacts: int,
                     attempts: list[tuple[datetime, str]],
                     failed_at: datetime, reason_text: str = "",
                     use_timing: bool = True) -> dict:
    """Run a scheduled sequence, stopping at the first success.

    `organic_p` is the probability the payment comes back on its own over the
    whole window, so it is charged ONCE rather than once per attempt --
    otherwise a schedule with more attempts would look better purely by
    counting the counterfactual repeatedly. Each attempt then contributes
    only its own incremental uplift.
    """
    if not attempts or action == NONE:
        rec, p = realise(rng, true_cause, organic_p, NONE, prior_contacts,
                         use_timing=False)
        return {"recovered": rec, "attempts_used": 0, "won_at": None,
                "p_first": p, "organic_only": True}

    # counterfactual draw first, once
    if comes_back_alone(rng, organic_p):
        return {"recovered": True, "attempts_used": 0, "won_at": None,
                "p_first": organic_p, "organic_only": True}

    used, p_first = 0, 0.0
    for i, (when, _why) in enumerate(attempts):
        used += 1
        p = attempt_odds(true_cause, action, prior_contacts + i, when, failed_at,
                         reason_text, use_timing)
        if i == 0:
            p_first = p
        if rng.random() < p:
            return {"recovered": True, "attempts_used": used,
                    "won_at": when.isoformat(timespec="minutes"),
                    "p_first": p_first, "organic_only": False}
    return {"recovered": False, "attempts_used": used, "won_at": None,
            "p_first": p_first, "organic_only": False}
