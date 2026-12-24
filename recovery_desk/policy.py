"""Action selection: expected value on UPLIFT, under a contact budget.

Two stages, and the second is the one that matters.

  Stage 1, per payment. For every feasible action,

      EV(a) = tau(a) * amount - cost(a) * attempts(a) - annoyance(a) * attempts(a)

  where `tau` is UPLIFT -- how much the action CHANGES the probability of
  recovery -- not P(recover | a). Because uplift is already a difference, the
  counterfactual is not subtracted again; doing nothing sits at the origin
  with tau = 0 and EV = 0, and any action scoring below it loses to it.

  That distinction is the whole project. Scoring on P(recover | a) would send
  us after customers who were going to pay regardless -- the most expensive
  possible customers, because we pay to acquire them twice.

  Stage 2, across the batch. Contacts are scarce. Ranking by raw EV spends the
  budget on large tickets that were recovering anyway; ranking by EV per unit
  cost is the fractional-knapsack solution and is what a portfolio manager
  does with a fixed risk budget. Note honestly where this bites and where it
  does not: within one channel the annoyance cost dominates and is uniform, so
  density ranking collapses onto EV ranking. The discrimination comes from
  attempt count and from channels with genuinely different costs.

`NONE` is a first-class action, not a fallback. A 180-rupee order does not
justify three WhatsApp messages, and the policy says so by choosing it on
about one treated payment in sixteen.

The prices here are EX ANTE: the policy pays for the plan it commits to. What
was actually sent is recorded separately by the executor, and `metrics`
reports both -- a planned cost the run did not incur is a fact worth seeing,
not an error to hide.
"""
from __future__ import annotations
from dataclasses import dataclass

from .config import (ACTION_COST_PAISE, ACTIONS, ANNOYANCE_COST_PAISE,
                     CONTACT_ACTIONS, CONTACT_BUDGET_FRAC, NONE,
                     VALUE_FRACTION, MANDATE_REAUTH, RETRY_SAME_RAIL,
                     SUGGEST_ALT_METHOD)


@dataclass
class Candidate:
    payment_id: str
    action: str
    tau_hat: float           # estimated uplift of the chosen action
    p_control: float         # estimated P(recover) if left alone
    ev_paise: float          # expected value net of cost
    cost_paise: float
    density: float           # EV per paise of cost -- the allocation key
    alternatives: dict


# Suggesting a different rail only exists while the customer is still on the
# checkout page -- seconds after the failure, not hours. Modelling it as
# available across a three-day schedule silently overstated it, because it
# costs nothing and so was very hard to beat. It now gets exactly one
# immediate attempt, which is what it actually is.
SINGLE_ATTEMPT_ACTIONS = {SUGGEST_ALT_METHOD}


def feasible_actions(payment: dict, cause_pred: str) -> list[str]:
    """Structural feasibility, distinct from the policy gates. A retry is not
    meaningful on a revoked mandate; a mandate re-auth is meaningless on a
    one-time checkout; an in-session method switch is meaningless once the
    customer has closed the tab."""
    acts = [NONE]
    if payment["is_subscription"]:
        acts += [MANDATE_REAUTH, RETRY_SAME_RAIL, "LINK_WHATSAPP",
                 "LINK_EMAIL", "LINK_SMS"]
    else:
        acts += [RETRY_SAME_RAIL, "LINK_WHATSAPP", "LINK_EMAIL", "LINK_SMS"]
        if payment["attempt_no"] == 1:      # still in session
            acts.append(SUGGEST_ALT_METHOD)
    # Human escalation is expensive, so it is offered only on larger tickets.
    # The threshold is also a data decision, not just an economic one: set it
    # at Rs 15,000 and only ~0.2% of payments ever qualify, so the exploration
    # log holds almost no examples, the estimator cannot learn the arm, and
    # the action becomes unchoosable in practice. Rs 5,000 keeps it genuinely
    # learnable while still reserving a person for payments worth a person.
    if payment["amount_paise"] >= 500_000:        # >= Rs 5,000
        acts.append("HUMAN_ESCALATE")
    if cause_pred == "HARD_DECLINE":
        return [NONE]
    return [a for a in acts if a in ACTIONS]


def score(payment: dict, cause_pred: str, tau_by_action: dict[str, float],
          p_control: float = 0.0, n_attempts: dict[str, int] | None = None
          ) -> Candidate:
    """Score every feasible action for one payment.

    `tau_by_action` is UPLIFT -- the causal effect of each action over doing
    nothing -- not P(recover | action). That distinction is the project: a
    response probability would have us chase people who were going to pay
    anyway, and they are the most expensive customers to acquire because we
    acquire them twice.

    Because uplift is already a difference, the counterfactual does not need
    subtracting again; EV is simply tau * amount - cost.
    """
    amount = payment["amount_paise"] * VALUE_FRACTION
    n_attempts = n_attempts or {}

    best, alts = None, {}
    for a, tau in tau_by_action.items():
        per_attempt = ACTION_COST_PAISE.get(a, 0)
        # A scheduled action costs once per attempt, not once per decision.
        cost = per_attempt * max(1, n_attempts.get(a, 1)) if a != NONE else 0
        if a in CONTACT_ACTIONS:
            cost += ANNOYANCE_COST_PAISE * max(1, n_attempts.get(a, 1))
        ev = (float(tau) * amount) - cost
        alts[a] = {"tau": round(float(tau), 4), "cost_paise": cost,
                   "attempts": n_attempts.get(a, 1) if a != NONE else 0,
                   "delta_ev_paise": round(float(ev), 1)}
        if a == NONE:
            continue                     # NONE is the origin: tau=0, ev=0
        if best is None or ev > best[1]:
            best = (a, ev, float(tau), cost)

    if best is None or best[1] <= 0:     # never spend to lose money
        action, ev, tau_hat, cost = NONE, 0.0, 0.0, 0
    else:
        action, ev, tau_hat, cost = best
    density = ev / cost if cost > 0 else (ev if ev > 0 else 0.0) * 1e6
    return Candidate(payment["payment_id"], action, tau_hat, p_control, ev,
                     cost, density, alts)


def allocate(candidates: list[Candidate], budget: int) -> list[Candidate]:
    """Spend the contact budget on the highest EV-per-rupee candidates first.
    Everything that misses the cut is demoted to NONE rather than dropped, so
    the batch still produces a decision row for every payment."""
    contact_c = [c for c in candidates if c.action in CONTACT_ACTIONS]
    other_c = [c for c in candidates if c.action not in CONTACT_ACTIONS]
    contact_c.sort(key=lambda c: c.density, reverse=True)

    kept, demoted = contact_c[:budget], contact_c[budget:]
    for c in demoted:
        c.alternatives["_budget"] = "demoted: contact budget exhausted"
        c.action, c.ev_paise, c.cost_paise, c.density = NONE, 0.0, 0, 0.0
    return other_c + kept + demoted


def budget_for(n_payments: int) -> int:
    return int(n_payments * CONTACT_BUDGET_FRAC)
