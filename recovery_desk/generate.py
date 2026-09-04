"""Synthetic corpus generator.

Design note for the panel: the generator produces TWO things that are kept
apart on purpose.

  1. Observable features  -> payments table. This is all the agent may see.
  2. Hidden truth         -> ground_truth table. True cause, the customer's
     latent intent, and organic_p (the probability they would have recovered
     on their own with no intervention at all).

The agent never reads ground_truth. That separation is what makes the
treated-vs-control comparison meaningful rather than circular.

Distributions are anchored to Razorpay's published India benchmarks: D2C
success rates around 68-74%, metro materially better than tier-3, evening
bank load depressing success, UPI the dominant and most reliable rail.
"""
from __future__ import annotations
import random
from datetime import datetime, timedelta, timezone

from . import db
from .config import CAUSES

# (failure_code, free-text reason, true_cause, weight) triples.
# Codes and reason strings follow Razorpay's actual error vocabulary so the
# rule classifier is doing real work rather than parsing a toy format.
FAILURE_CATALOG = [
    ("BAD_REQUEST_ERROR", "Payment failed because of insufficient funds in the account", "CUSTOMER_FIXABLE", 16),
    ("BAD_REQUEST_ERROR", "Payment processing failed due to error at bank or wallet gateway", "ISSUER_TRANSIENT", 14),
    ("GATEWAY_ERROR", "Payment failed due to a temporary issue at the issuing bank", "ISSUER_TRANSIENT", 13),
    ("GATEWAY_ERROR", "Your payment could not be completed as the bank server was down", "ISSUER_TRANSIENT", 9),
    ("BAD_REQUEST_ERROR", "Payment was not completed on time. The UPI collect request expired", "CUSTOMER_FIXABLE", 11),
    ("BAD_REQUEST_ERROR", "Payment failed as the card has expired", "CUSTOMER_FIXABLE", 5),
    ("BAD_REQUEST_ERROR", "Payment failed due to incorrect OTP or authentication failure", "CUSTOMER_FIXABLE", 8),
    ("BAD_REQUEST_ERROR", "International cards are not supported for this merchant", "METHOD_MISMATCH", 4),
    ("BAD_REQUEST_ERROR", "This payment method is not enabled for the amount attempted", "METHOD_MISMATCH", 4),
    ("BAD_REQUEST_ERROR", "Card issuer declined the transaction for this merchant category", "METHOD_MISMATCH", 3),
    ("BAD_REQUEST_ERROR", "Autopay mandate has been revoked by the customer", "MANDATE_LIMIT", 4),
    ("BAD_REQUEST_ERROR", "Debit amount exceeds the maximum limit set on the UPI Autopay mandate", "MANDATE_LIMIT", 5),
    ("BAD_REQUEST_ERROR", "The mandate has expired and needs to be re-authorised", "MANDATE_LIMIT", 3),
    ("BAD_REQUEST_ERROR", "Card reported lost or stolen by the issuing bank", "HARD_DECLINE", 2),
    ("BAD_REQUEST_ERROR", "Transaction blocked by issuer risk rules. Do not honour", "HARD_DECLINE", 3),
    ("BAD_REQUEST_ERROR", "The account is closed or frozen", "HARD_DECLINE", 2),
]

METHODS = [("upi", 58), ("card", 26), ("netbanking", 11), ("wallet", 5)]
TIERS = [("metro", 46), ("tier2", 33), ("tier3", 21)]
TIER_INTENT = {"metro": 0.62, "tier2": 0.52, "tier3": 0.43}

# Baseline self-recovery propensity by cause, before customer/context effects.
# A hard decline never self-recovers; a transient issuer blip often does.
CAUSE_ORGANIC = {
    "ISSUER_TRANSIENT": 0.22,
    "CUSTOMER_FIXABLE": 0.11,
    "METHOD_MISMATCH": 0.05,
    "MANDATE_LIMIT": 0.04,
    "HARD_DECLINE": 0.00,
}


# Paraphrases and merchant-specific free text. Real gateway reasons are not
# drawn from a clean enum: acquirers word things differently, merchants append
# their own copy, and some messages are simply uninformative. Without this the
# rule classifier would be reading back the generator's own labels and any
# accuracy number would be meaningless.
REASON_NOISE = [
    (0.34, lambda r, s: s),                                  # verbatim
    (0.16, lambda r, s: s.lower()),
    (0.12, lambda r, s: s.split(".")[0][:48]),               # truncated
    (0.10, lambda r, s: f"{s} (ref {r.randrange(10**6):06d})"),
    (0.09, lambda r, s: "Transaction declined by bank"),     # uninformative
    (0.07, lambda r, s: "Payment unsuccessful. Please try another method."),
    (0.06, lambda r, s: f"ERR_{r.randrange(100,999)}: unable to process"),
    (0.06, lambda r, s: "The transaction could not be completed"),
]


def _noisy_reason(rng: random.Random, reason: str) -> str:
    x, acc = rng.random(), 0.0
    for w, fn in REASON_NOISE:
        acc += w
        if x <= acc:
            return fn(rng, reason)
    return reason


def _weighted(rng: random.Random, pairs):
    total = sum(w for _, w in pairs)
    x = rng.uniform(0, total)
    acc = 0.0
    for item, w in pairs:
        acc += w
        if x <= acc:
            return item
    return pairs[-1][0]


def _amount(rng: random.Random, is_sub: bool) -> int:
    """Log-normal-ish ticket sizes in paise. Subscriptions cluster tighter."""
    if is_sub:
        base = rng.choice([9900, 14900, 19900, 29900, 49900, 79900, 129900])
        return base
    v = rng.lognormvariate(6.6, 1.05)     # ~ Rs 250 median, long right tail
    return int(max(4900, min(v * 100, 8_000_000)))


def generate(con, corpus: str, n: int, seed: int, start: datetime | None = None):
    rng = random.Random(f"{seed}:{corpus}")
    start = start or datetime(2026, 8, 1, tzinfo=timezone.utc)
    n_customers = max(60, n // 4)
    n_merchants = 12

    made = 0
    for i in range(n):
        pid = f"pay_{corpus[:1]}{seed}{i:06d}"
        cust = f"cust_{rng.randrange(n_customers):05d}"
        merch = f"acc_{rng.randrange(n_merchants):03d}"
        method = _weighted(rng, METHODS)
        tier = _weighted(rng, TIERS)
        is_sub = 1 if rng.random() < 0.28 else 0

        code, reason, cause = _weighted(
            rng, [(tuple(f), w) for *f, w in FAILURE_CATALOG]
        )
        # Mandate causes only make sense on subscriptions; resample if not.
        if cause == "MANDATE_LIMIT" and not is_sub:
            is_sub = 1
        if is_sub and cause == "METHOD_MISMATCH" and rng.random() < 0.5:
            cause, code, reason = ("MANDATE_LIMIT", "BAD_REQUEST_ERROR",
                                   "The mandate has expired and needs to be re-authorised")

        # Evening bank load: 19:00-22:00 carries disproportionate failures.
        hour = rng.choices(
            population=list(range(24)),
            weights=[2,1,1,1,1,2,3,4,5,6,7,7,8,8,7,7,8,9,11,14,14,12,7,4],
        )[0]
        ts = start + timedelta(days=rng.randrange(0, 21), hours=hour,
                               minutes=rng.randrange(60))

        prior_fail = rng.choices([0,1,2,3,4], weights=[52,26,13,6,3])[0]
        prior_succ = rng.choices([0,1,2,5,12], weights=[30,25,22,16,7])[0]
        attempt_no = 1 + rng.choices([0,1,2], weights=[74,20,6])[0]
        amount = _amount(rng, bool(is_sub))
        opted_out = 1 if rng.random() < 0.035 else 0

        # ---- hidden truth -------------------------------------------------
        intent = min(0.97, max(0.02, rng.gauss(TIER_INTENT[tier], 0.16)
                               + 0.045 * min(prior_succ, 6)
                               - 0.05 * prior_fail))
        organic = CAUSE_ORGANIC[cause] * (0.55 + 0.9 * intent)
        if amount > 500_000:            # big tickets: people chase them harder
            organic *= 1.18
        if amount < 20_000:
            organic *= 0.85
        if is_sub:                      # dunning windows retry on their own
            organic *= 1.25
        if attempt_no >= 3:
            organic *= 0.6
        organic = float(min(0.75, max(0.0, organic)))

        observed_reason = _noisy_reason(rng, reason)
        con.execute(
            "INSERT OR REPLACE INTO payments VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, corpus, merch, cust, amount, method, is_sub, code, observed_reason,
             ts.isoformat(timespec="seconds"), hour, attempt_no, prior_fail,
             prior_succ, tier, opted_out),
        )
        con.execute("INSERT OR REPLACE INTO ground_truth VALUES (?,?,?,?)",
                    (pid, cause, intent, organic))
        made += 1
    con.commit()
    return made


def main(seed: int, n_history: int, n_batch: int, db_path: str | None = None):
    con = db.connect(db_path)
    db.init(con)
    con.execute("DELETE FROM payments")
    con.execute("DELETE FROM ground_truth")
    h = generate(con, "history", n_history, seed,
                 start=datetime(2026, 6, 1, tzinfo=timezone.utc))
    b = generate(con, "batch", n_batch, seed,
                 start=datetime(2026, 8, 1, tzinfo=timezone.utc))
    con.commit()
    return h, b
