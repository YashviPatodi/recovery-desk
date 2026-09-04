"""Policy scores UPLIFT, not response probability. These tests pin that down,
because the difference is the whole argument of the project."""
from recovery_desk import policy
from recovery_desk.config import LINK_WHATSAPP, NONE, RETRY_SAME_RAIL


def pay(amount, sub=0):
    return dict(payment_id="p", amount_paise=amount, is_subscription=sub,
                opted_out=0, attempt_no=1)


def test_small_ticket_is_not_worth_a_whatsapp():
    """Rs 180 order, 3 points of uplift: Rs 5.40 of expected gain against
    Rs 0.65 of send cost plus Rs 12 of goodwill. Correct answer is nothing."""
    c = policy.score(pay(18000), "CUSTOMER_FIXABLE",
                     {NONE: 0.0, LINK_WHATSAPP: 0.03}, p_control=0.10)
    assert c.action == NONE


def test_large_ticket_justifies_the_contact():
    c = policy.score(pay(900000), "CUSTOMER_FIXABLE",
                     {NONE: 0.0, LINK_WHATSAPP: 0.12}, p_control=0.10)
    assert c.action == LINK_WHATSAPP and c.ev_paise > 0


def test_zero_uplift_is_never_bought_however_likely_the_recovery():
    """The trap this project exists to avoid: a customer with a 40% chance of
    paying anyway looks like a great target to a response model. If the action
    changes nothing, it is worth nothing."""
    c = policy.score(pay(2_000_000), "ISSUER_TRANSIENT",
                     {NONE: 0.0, LINK_WHATSAPP: 0.0}, p_control=0.40)
    assert c.action == NONE and c.ev_paise == 0


def test_negative_uplift_is_rejected():
    """Sleeping dogs: contacting them makes things worse."""
    c = policy.score(pay(2_000_000), "CUSTOMER_FIXABLE",
                     {NONE: 0.0, LINK_WHATSAPP: -0.05}, p_control=0.20)
    assert c.action == NONE


def test_repeated_attempts_are_charged_for():
    """A three-attempt schedule costs three sends, not one. Pricing it once
    would make every schedule look cheaper the longer it ran."""
    one = policy.score(pay(400000), "CUSTOMER_FIXABLE",
                       {NONE: 0.0, LINK_WHATSAPP: 0.10}, p_control=0.1,
                       n_attempts={LINK_WHATSAPP: 1})
    three = policy.score(pay(400000), "CUSTOMER_FIXABLE",
                         {NONE: 0.0, LINK_WHATSAPP: 0.10}, p_control=0.1,
                         n_attempts={LINK_WHATSAPP: 3})
    assert three.ev_paise < one.ev_paise
    assert three.cost_paise == 3 * one.cost_paise


def test_hard_decline_has_only_one_feasible_action():
    assert policy.feasible_actions(pay(500000), "HARD_DECLINE") == [NONE]


def test_mandate_reauth_only_offered_on_subscriptions():
    assert "MANDATE_REAUTH" not in policy.feasible_actions(pay(50000, sub=0),
                                                           "MANDATE_LIMIT")
    assert "MANDATE_REAUTH" in policy.feasible_actions(pay(50000, sub=1),
                                                       "MANDATE_LIMIT")


def test_budget_demotes_lowest_density_first():
    cands = [policy.score(pay(a), "CUSTOMER_FIXABLE",
                          {NONE: 0.0, LINK_WHATSAPP: 0.15}, p_control=0.1)
             for a in (2_000_000, 1_000_000, 400_000)]
    kept = policy.allocate(cands, budget=2)
    demoted = [c for c in kept if c.action == NONE]
    assert len(demoted) == 1
    assert "_budget" in demoted[0].alternatives


def test_density_prefers_the_cheaper_route_to_the_same_value():
    """Where EV-per-cost earns its keep: two payments with identical expected
    value, one of which needs a three-attempt schedule to get there. The
    cheap one should win the budget slot.

    Note honestly what this does NOT do: within a single channel the annoyance
    cost dominates and is uniform, so density ranking collapses onto EV
    ranking. The discrimination comes from attempt count and from channels
    with genuinely different costs -- not from the amount.
    """
    cheap = policy.score(pay(600_000), "CUSTOMER_FIXABLE",
                         {NONE: 0.0, LINK_WHATSAPP: 0.20}, p_control=0.1,
                         n_attempts={LINK_WHATSAPP: 1})
    dear = policy.score(pay(600_000), "CUSTOMER_FIXABLE",
                        {NONE: 0.0, LINK_WHATSAPP: 0.20}, p_control=0.1,
                        n_attempts={LINK_WHATSAPP: 3})
    assert cheap.density > dear.density
    assert cheap.ev_paise > dear.ev_paise


def test_silent_retries_outrank_contacts_per_rupee():
    """A background authorisation costs 50 paise and disturbs nobody; a
    WhatsApp costs the send plus Rs 12 of goodwill. Per rupee spent the retry
    should win, and the contact budget only governs the ones that reach a
    human anyway."""
    retry = policy.score(pay(5_000_000), "ISSUER_TRANSIENT",
                         {NONE: 0.0, RETRY_SAME_RAIL: 0.05}, p_control=0.3)
    contact = policy.score(pay(5_000_000), "CUSTOMER_FIXABLE",
                           {NONE: 0.0, LINK_WHATSAPP: 0.05}, p_control=0.3)
    assert retry.density > contact.density
