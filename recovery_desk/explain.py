"""The decision engine, exposed for one hypothetical payment at a time.

The batch runner answers "what did we do to two thousand payments". This
module answers "what would we do to THIS one, and why" -- the same code path,
one row, with every intermediate value kept instead of discarded.

It exists because a number you cannot decompose is a number nobody should
trust. Every figure this returns carries the arithmetic that produced it and
a provenance tag saying what kind of claim it is:

    estimated   a model output      (tau, p_control)
    assumed     a constant we chose (costs, the goodwill price)
    derived     arithmetic on those (expected value)
    simulated   an outcome from the generative model, not the world
    observed    a fact recorded in the ledger

Those four words are the honest core of the whole project. A reviewer should
never have to guess which kind of number they are looking at.
"""
from __future__ import annotations
import math
from datetime import datetime

from . import gates, policy, timing
from .config import (ACTION_COST_PAISE, ANNOYANCE_COST_PAISE, CONTACT_ACTIONS,
                     MAX_ATTEMPTS_PER_PAYMENT, NONE, QUIET_HOURS,
                     VALUE_FRACTION)

# Plain-English names. The UI must never show an enum to a reviewer.
LABEL = {
    NONE: "Do nothing",
    "RETRY_SAME_RAIL": "Retry silently",
    "SUGGEST_ALT_METHOD": "Offer another method",
    "LINK_WHATSAPP": "Payment link by WhatsApp",
    "LINK_EMAIL": "Payment link by email",
    "LINK_SMS": "Payment link by SMS",
    "MANDATE_REAUTH": "Ask to re-authorise the mandate",
    "HUMAN_ESCALATE": "Hand to a human",
}
BLURB = {
    NONE: "Leave this payment alone and let the customer act on their own.",
    "RETRY_SAME_RAIL": "Re-attempt the same route in the background. Costs half a "
                       "rupee of compute and disturbs nobody.",
    "SUGGEST_ALT_METHOD": "Offer a different payment method while the customer is "
                          "still on the page. One shot, immediately.",
    "LINK_WHATSAPP": "Send a fresh payment link over WhatsApp. Highest reach, "
                     "highest goodwill cost.",
    "LINK_EMAIL": "Send a link by email. Cheap, and largely ignored.",
    "LINK_SMS": "Send a link by SMS. Middling on both counts.",
    "MANDATE_REAUTH": "Ask the customer to re-authorise the autopay mandate. The "
                      "only thing that works once a mandate has lapsed.",
    "HUMAN_ESCALATE": "Put it in front of a person. Expensive, so only worth it on "
                      "large tickets.",
}

CAUSE_LABEL = {
    "ISSUER_TRANSIENT": "Bank or gateway blip",
    "CUSTOMER_FIXABLE": "Customer has to act",
    "METHOD_MISMATCH": "This method cannot work here",
    "MANDATE_LIMIT": "Autopay mandate lapsed",
    "HARD_DECLINE": "Dead end, will never succeed",
}
CAUSE_BLURB = {
    "ISSUER_TRANSIENT": "The bank was briefly unavailable. Nothing is wrong with the "
                        "customer or the card, and it usually clears within hours.",
    "CUSTOMER_FIXABLE": "Insufficient funds, a mistyped code, an expired card. It "
                        "needs the customer to do something.",
    "METHOD_MISMATCH": "The payment method is blocked for this merchant or amount. "
                       "Retrying the same route is pointless; switching rails is not.",
    "MANDATE_LIMIT": "The recurring-payment authorisation has expired, been revoked, "
                     "or is capped below this amount. Only re-authorisation helps.",
    "HARD_DECLINE": "The issuer has refused permanently: a stolen card, a closed "
                    "account. No action can recover this, so the correct move is to "
                    "stop and stop cheaply.",
}


def _days_to_refresh(failed: datetime) -> float:
    return round((timing.next_salary_day(failed) - failed).total_seconds() / 86400.0, 2)


def features(*, amount_paise: int, cause: str, method: str, tier: str,
             is_subscription: int, hour: int, attempt_no: int,
             prior_failures: int, prior_successes: int, prior_contacts: int,
             failed_at: datetime) -> dict:
    """Exactly the feature vector `runner._features` builds. Kept in step by
    the test in tests/test_explain.py, which fails if the two drift apart."""
    return {
        "method": method, "tier": tier, "cause_pred": cause,
        "log_amount": math.log10(max(1, amount_paise)),
        "hour": hour, "attempt_no": attempt_no,
        "prior_failures": prior_failures, "prior_successes": prior_successes,
        "is_subscription": is_subscription, "prior_contacts": prior_contacts,
        "days_to_refresh": _days_to_refresh(failed_at),
    }


def explain(model, *, amount_paise: int, cause: str, method: str = "upi",
            tier: str = "metro", is_subscription: int = 0, hour: int = 14,
            attempt_no: int = 1, prior_failures: int = 0,
            prior_successes: int = 1, prior_contacts: int = 0,
            opted_out: int = 0, reason_text: str = "",
            failed_at: datetime | None = None,
            adaptive: bool = True) -> dict:
    """Score one hypothetical payment and return every step of the reasoning."""
    failed_at = failed_at or datetime(2026, 8, 20, hour, 4)
    failed_at = failed_at.replace(hour=hour)

    payment = {
        "payment_id": "explorer", "amount_paise": amount_paise,
        "is_subscription": is_subscription, "opted_out": opted_out,
        "attempt_no": attempt_no, "customer_id": "explorer",
        "merchant_id": "explorer", "method": method,
        "hour_of_day": hour, "tier": tier,
    }
    feat = [features(amount_paise=amount_paise, cause=cause, method=method,
                     tier=tier, is_subscription=is_subscription, hour=hour,
                     attempt_no=attempt_no, prior_failures=prior_failures,
                     prior_successes=prior_successes,
                     prior_contacts=prior_contacts, failed_at=failed_at)]

    p_control = float(model.p_control(feat)[0])
    feasible = policy.feasible_actions(payment, cause)
    amount = amount_paise * VALUE_FRACTION

    options = []
    for a in feasible:
        plan = _plan_for(a, cause, failed_at, reason_text, adaptive)
        n = max(1, len(plan)) if a != NONE else 0
        tau = 0.0 if a == NONE else float(model.tau(feat, a)[0])

        send = ACTION_COST_PAISE.get(a, 0) * n
        annoy = ANNOYANCE_COST_PAISE * n if a in CONTACT_ACTIONS else 0
        cost = send + annoy
        ev = tau * amount - cost

        gr = gates.evaluate(
            action=a, payment=payment, cause_pred=cause,
            contacts_in_window=prior_contacts, merchant_contacts_today=0,
            send_hour=(plan[0][0].hour if plan else hour))

        options.append({
            "action": a, "label": LABEL.get(a, a), "blurb": BLURB.get(a, ""),
            "tau": tau, "p_control": p_control,
            # How many times this action was actually tried in the training
            # log, and how much of a raw estimate it has therefore earned.
            # An action nobody has tried cannot be estimated, and the honest
            # consequence is that it never wins -- visible here rather than
            # buried.
            "arm_n": int(getattr(model, "arm_n", lambda _a: 0)(a)),
            "trust": float(getattr(model, "shrinkage", lambda _a: 1.0)(a)),
            "p_with_action": min(0.99, max(0.0, p_control + tau)),
            "attempts": n,
            "cost_send_paise": send, "cost_annoyance_paise": annoy,
            "cost_paise": cost, "ev_paise": ev,
            "allowed": gr.allowed, "block_reason": gr.reason,
            "gates": gr.checks,
            "is_contact": a in CONTACT_ACTIONS,
            "schedule": [{"at": w.isoformat(timespec="minutes"), "why": y}
                         for w, y in plan],
            "arithmetic": (
                f"{tau:+.4f} × ₹{amount_paise/100:,.2f} − ₹{cost/100:,.2f} "
                f"= ₹{ev/100:,.2f}" if a != NONE else
                "doing nothing is the origin: no change, no cost, no value"),
        })

    allowed = [o for o in options if o["allowed"] and o["action"] != NONE]
    positive = [o for o in allowed if o["ev_paise"] > 0]
    ranked = sorted(positive, key=lambda o: o["ev_paise"], reverse=True)

    if ranked:
        chosen, runner_up = ranked[0], (ranked[1] if len(ranked) > 1 else None)
        why = _why(chosen, runner_up, amount_paise, p_control)
    else:
        chosen, runner_up = next(o for o in options if o["action"] == NONE), None
        why = _why_nothing(options, amount_paise)

    blocked = [o for o in options
               if not o["allowed"] and o["action"] != NONE and o["ev_paise"] > 0]
    best_blocked = max(blocked, key=lambda o: o["ev_paise"], default=None)

    break_even = None
    if chosen["action"] != NONE and chosen["tau"] > 0:
        # The amount at which this action stops paying for itself. Far more
        # useful than any single verdict, because it shows the reader where
        # the boundary is rather than only which side of it we are on.
        break_even = chosen["cost_paise"] / chosen["tau"] / 100.0

    return {
        "break_even_rupees": break_even,
        "input": {
            "amount_rupees": amount_paise / 100, "cause": cause,
            "cause_label": CAUSE_LABEL.get(cause, cause),
            "cause_blurb": CAUSE_BLURB.get(cause, ""),
            "method": method, "tier": tier,
            "is_subscription": bool(is_subscription), "hour": hour,
            "attempt_no": attempt_no, "prior_contacts": prior_contacts,
            "opted_out": bool(opted_out),
            "failed_at": failed_at.isoformat(timespec="minutes"),
        },
        "baseline": {
            "p_control": p_control,
            "expected_without_us_rupees": p_control * amount_paise / 100,
            "note": "what this payment is worth to us before we do anything. "
                    "money that is not ours to claim under any circumstances",
        },
        "options": sorted(options, key=lambda o: -o["ev_paise"]),
        "chosen": chosen, "runner_up": runner_up, "why": why,
        "best_blocked": best_blocked,
        "provenance": {
            "tau": "estimated", "p_control": "estimated",
            "costs": "assumed", "ev": "derived",
            "outcome": "simulated (this screen makes no claim about a real payment)",
        },
    }


def _plan_for(action, cause, failed_at, reason_text, adaptive):
    if action == NONE:
        return []
    if action in policy.SINGLE_ATTEMPT_ACTIONS:
        return [(failed_at, "in-session switch: only possible before the customer "
                            "leaves the page")]
    plan = timing.schedule(cause, failed_at, adaptive=adaptive,
                           customer_visible=action in CONTACT_ACTIONS,
                           reason_text=reason_text)
    if action == "HUMAN_ESCALATE":
        plan = plan[:1] or [(failed_at, "immediate")]
    return plan[:MAX_ATTEMPTS_PER_PAYMENT]


def _why(chosen, runner_up, amount_paise, p_control) -> str:
    """One sentence in the language of MOVEMENT, never of response.

    'A high probability of responding' is exactly the framing this project
    argues against, so the copy is written to make the right sentence the
    easy one to say.
    """
    amt = amount_paise / 100
    lead = (f"{chosen['label']} moves this payment's odds by "
            f"{chosen['tau']*100:.1f} points")
    if runner_up:
        margin = (chosen["ev_paise"] - runner_up["ev_paise"]) / 100
        lead += (f", against {runner_up['tau']*100:.1f} for "
                 f"{runner_up['label'].lower()}")
        tail = (f", worth ₹{chosen['tau']*amt:,.0f} of movement on a ₹{amt:,.0f} "
                f"payment, and ₹{margin:,.0f} ahead of the next best option after "
                f"its ₹{chosen['cost_paise']/100:,.2f} of sending and goodwill cost.")
    else:
        tail = (f", worth ₹{chosen['tau']*amt:,.0f} of movement on a ₹{amt:,.0f} "
                f"payment, against ₹{chosen['cost_paise']/100:,.2f} of cost. "
                f"No other permitted action pays for itself.")
    return lead + tail


def _why_nothing(options, amount_paise) -> str:
    amt = amount_paise / 100
    blocked = [o for o in options if not o["allowed"] and o["action"] != NONE]
    if blocked and all(o["block_reason"] == blocked[0]["block_reason"] for o in blocked):
        r = blocked[0]["block_reason"]
        human = {
            "opted_out": "this customer has opted out of messages, and that "
                         "overrides every economic argument",
            "hard_decline": "the issuer has refused permanently, so no action can "
                            "recover this payment and every rupee spent is wasted",
            "max_attempts": "we have already tried the maximum number of times",
            "contact_cap": "we have already contacted this customer as often as the "
                           "weekly cap allows",
            "quiet_hours": "every permitted send lands inside quiet hours",
            "merchant_cap": "this merchant has hit its daily contact cap",
        }.get(r, r)
        return f"Nothing is permitted here: {human}."
    best = max((o for o in options if o["action"] != NONE),
               key=lambda o: o["ev_paise"], default=None)
    if best is None:
        return ("This is a dead end. The issuer has refused permanently, so no "
                "action can recover it. The correct move is to stop immediately "
                "and spend nothing. Chasing it would cost real money for a "
                "guaranteed zero.")
    return (f"Doing nothing wins. The best alternative, {best['label'].lower()}, "
            f"would move the odds by {best['tau']*100:.1f} points, worth "
            f"₹{best['tau']*amt:,.2f} on a ₹{amt:,.0f} payment, but costs "
            f"₹{best['cost_paise']/100:,.2f} to send, so it loses money. A small "
            f"order does not justify the contact.")
