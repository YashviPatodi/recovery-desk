import pytest
from recovery_desk import gates
from recovery_desk.config import LINK_WHATSAPP, NONE, RETRY_SAME_RAIL


def pay(**kw):
    base = dict(payment_id="p1", opted_out=0, attempt_no=1, amount_paise=50000,
                is_subscription=0, customer_id="c1", merchant_id="m1",
                method="upi", hour_of_day=14)
    base.update(kw)
    return base


def test_none_action_always_allowed():
    g = gates.evaluate(action=NONE, payment=pay(), cause_pred="HARD_DECLINE",
                       contacts_in_window=99, merchant_contacts_today=99999,
                       send_hour=3)
    assert g.allowed


def test_opt_out_blocks_and_wins_over_everything():
    g = gates.evaluate(action=LINK_WHATSAPP, payment=pay(opted_out=1),
                       cause_pred="ISSUER_TRANSIENT", contacts_in_window=0,
                       merchant_contacts_today=0, send_hour=14)
    assert not g.allowed and g.reason == "opted_out"


def test_hard_decline_stops_even_non_contact_actions():
    g = gates.evaluate(action=RETRY_SAME_RAIL, payment=pay(),
                       cause_pred="HARD_DECLINE", contacts_in_window=0,
                       merchant_contacts_today=0, send_hour=14)
    assert not g.allowed and g.reason == "hard_decline"


def test_quiet_hours_block_contacts_but_not_retries():
    blocked = gates.evaluate(action=LINK_WHATSAPP, payment=pay(),
                             cause_pred="CUSTOMER_FIXABLE", contacts_in_window=0,
                             merchant_contacts_today=0, send_hour=23)
    allowed = gates.evaluate(action=RETRY_SAME_RAIL, payment=pay(),
                             cause_pred="ISSUER_TRANSIENT", contacts_in_window=0,
                             merchant_contacts_today=0, send_hour=23)
    assert not blocked.allowed and blocked.reason == "quiet_hours"
    assert allowed.allowed, "a silent retry at 23:00 disturbs nobody"


def test_contact_cap():
    g = gates.evaluate(action=LINK_WHATSAPP, payment=pay(),
                       cause_pred="CUSTOMER_FIXABLE", contacts_in_window=3,
                       merchant_contacts_today=0, send_hour=12)
    assert not g.allowed and g.reason == "contact_cap"


def test_every_evaluation_records_its_checks():
    g = gates.evaluate(action=LINK_WHATSAPP, payment=pay(),
                       cause_pred="CUSTOMER_FIXABLE", contacts_in_window=0,
                       merchant_contacts_today=0, send_hour=12)
    assert g.checks and all("gate" in c for c in g.checks)


def test_opt_out_blocks_contact_but_not_a_silent_retry():
    """Opting out means "do not contact me", not "do not process the payment
    I already authorised". Caught by the Decision Explorer, which greyed out a
    background retry for an opted-out customer."""
    p = pay(opted_out=1)
    blocked = gates.evaluate(action=LINK_WHATSAPP, payment=p,
                             cause_pred="CUSTOMER_FIXABLE", contacts_in_window=0,
                             merchant_contacts_today=0, send_hour=14)
    allowed = gates.evaluate(action=RETRY_SAME_RAIL, payment=p,
                             cause_pred="ISSUER_TRANSIENT", contacts_in_window=0,
                             merchant_contacts_today=0, send_hour=14)
    assert not blocked.allowed and blocked.reason == "opted_out"
    assert allowed.allowed, "a silent retry contacts nobody"


def test_human_escalation_respects_opt_out():
    """It reaches a person, so it counts as contact."""
    g = gates.evaluate(action="HUMAN_ESCALATE", payment=pay(opted_out=1),
                       cause_pred="ISSUER_TRANSIENT", contacts_in_window=0,
                       merchant_contacts_today=0, send_hour=14)
    assert not g.allowed and g.reason == "opted_out"
