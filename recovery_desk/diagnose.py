"""Cause classification: rules first, model only for the residue.

This ordering is deliberate and is the answer to "why does this need an LLM?".
Roughly four fifths of failures carry an unambiguous signature and are resolved
by a deterministic rule in microseconds for zero cost. The LLM is reserved for
free-text gateway reasons the rulebook does not recognise. If no LLM is
configured the fallback is a conservative prior, and the pipeline still runs.
"""
from __future__ import annotations
import os
import re

from .config import CAUSES

# Ordered rules. First match wins. Each is a (regex, cause, label) triple and
# the label is what appears in the audit ledger, so a reviewer can see exactly
# which rule fired on any given payment.
RULES: list[tuple[re.Pattern, str, str]] = [
    (re.compile(r"lost or stolen|do not honour|do not honor|account is closed|frozen", re.I),
     "HARD_DECLINE", "r_hard_block"),
    (re.compile(r"blocked by issuer risk|fraud", re.I),
     "HARD_DECLINE", "r_risk_block"),
    (re.compile(r"mandate", re.I),
     "MANDATE_LIMIT", "r_mandate"),
    (re.compile(r"insufficient funds|low balance", re.I),
     "CUSTOMER_FIXABLE", "r_funds"),
    (re.compile(r"expired|not completed on time|collect request", re.I),
     "CUSTOMER_FIXABLE", "r_expiry"),
    (re.compile(r"otp|authentication fail|3ds|incorrect pin", re.I),
     "CUSTOMER_FIXABLE", "r_auth"),
    (re.compile(r"international cards|not supported|not enabled|merchant category", re.I),
     "METHOD_MISMATCH", "r_method"),
    (re.compile(r"bank server was down|temporary issue|gateway|bank or wallet", re.I),
     "ISSUER_TRANSIENT", "r_gateway"),
]


def classify_rule(failure_code: str, reason: str) -> tuple[str | None, str]:
    for pat, cause, label in RULES:
        if pat.search(reason or ""):
            return cause, label
    return None, "r_none"


_LLM_PROMPT = """You classify failed payment reasons for an Indian payment gateway.
Return exactly one label from this list and nothing else:
ISSUER_TRANSIENT, CUSTOMER_FIXABLE, METHOD_MISMATCH, MANDATE_LIMIT, HARD_DECLINE

Definitions:
- ISSUER_TRANSIENT: bank or gateway side, a retry would likely succeed
- CUSTOMER_FIXABLE: customer must act (funds, re-enter, complete on time)
- METHOD_MISMATCH: this method cannot work here, route to another method
- MANDATE_LIMIT: autopay mandate revoked, expired or limit exceeded
- HARD_DECLINE: will never succeed, stop attempting

failure_code: {code}
reason: {reason}
label:"""


def classify_llm(failure_code: str, reason: str) -> tuple[str, str]:
    """Optional. Returns (cause, source). Never raises: a classifier outage
    must degrade the batch, not stop it."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return "ISSUER_TRANSIENT", "llm_unavailable_prior"
    try:
        import anthropic  # imported lazily so the dep stays optional
        client = anthropic.Anthropic(api_key=key)
        msg = client.messages.create(
            model=os.environ.get("LLM_MODEL", "claude-sonnet-4-5"),
            max_tokens=12,
            messages=[{"role": "user",
                       "content": _LLM_PROMPT.format(code=failure_code, reason=reason)}],
        )
        out = (msg.content[0].text or "").strip().upper()
        return (out if out in CAUSES else "ISSUER_TRANSIENT"), "llm"
    except Exception:
        return "ISSUER_TRANSIENT", "llm_error_prior"


def classify(failure_code: str, reason: str, use_llm: bool = False) -> tuple[str, str]:
    cause, label = classify_rule(failure_code, reason)
    if cause:
        return cause, label
    if use_llm:
        return classify_llm(failure_code, reason)
    return "ISSUER_TRANSIENT", "prior_no_llm"
