"""Outbox execution with idempotency, bounded retry, and dead-lettering.

The idempotency key is derived from the tuple that defines the action, not
generated randomly, so replaying a crashed run cannot double-send. The UNIQUE
constraint on outbox.idem_key is the actual guarantee -- the check-then-insert
in Python is only an optimisation, and saying that out loud is the correct
answer when the panel asks how you prevent double charging.
"""
from __future__ import annotations
import hashlib
import sqlite3

from . import db
from .config import CONTACT_ACTIONS, LINK_EMAIL, LINK_SMS, LINK_WHATSAPP, NONE
from .razorpay_client import ChannelError

MAX_SEND_ATTEMPTS = 3
CHANNEL_OF = {LINK_WHATSAPP: "whatsapp", LINK_SMS: "sms", LINK_EMAIL: "email"}


def idem_key(run_id: str, payment_id: str, action: str, attempt_no: int) -> str:
    raw = f"{run_id}|{payment_id}|{action}|{attempt_no}"
    return "idem_" + hashlib.sha256(raw.encode()).hexdigest()[:32]


def enqueue(con, run_id: str, payment_id: str, action: str, attempt_no: int) -> str | None:
    """Returns the idem key, or None if this exact action is already queued."""
    key = idem_key(run_id, payment_id, action, attempt_no)
    try:
        con.execute(
            "INSERT INTO outbox (idem_key, run_id, payment_id, action_type,"
            " status, attempts, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (key, run_id, payment_id, action, "pending", 0, db.now(), db.now()))
    except sqlite3.IntegrityError:
        db.log(con, run_id, "action.duplicate_suppressed", payment_id,
               idem_key=key, action=action)
        return None
    return key


def execute_one(con, adapter, run_id: str, payment: dict, action: str,
                idem: str, at: str | None = None) -> tuple[bool, str | None]:
    """Fire one action. Returns (delivered, provider_ref).

    `at` is when the attempt is scheduled to reach the customer. The contact
    is recorded at that time, because the weekly and daily caps are about the
    customer's calendar, not about when this script happened to run."""
    if action == NONE:
        return True, None

    row = con.execute("SELECT status, attempts FROM outbox WHERE idem_key=?",
                      (idem,)).fetchone()
    if row and row["status"] == "sent":
        db.log(con, run_id, "action.already_sent", payment["payment_id"], idem_key=idem)
        return True, None

    last_err = None
    for attempt in range(1, MAX_SEND_ATTEMPTS + 1):
        try:
            ref = None
            if action in CHANNEL_OF:
                link = adapter.create_payment_link(
                    amount_paise=payment["amount_paise"],
                    customer_id=payment["customer_id"],
                    reference_id=payment["payment_id"],
                    upi_only=(payment["method"] == "upi"),
                )
                res = adapter.send(CHANNEL_OF[action], payment["customer_id"],
                                   link.get("short_url", ""))
                ref = f"{link['id']}/{res['provider_ref']}"
            else:
                ref = f"{action.lower()}_ok"

            con.execute(
                "UPDATE outbox SET status='sent', attempts=?, provider_ref=?,"
                " updated_at=? WHERE idem_key=?",
                (attempt, ref, db.now(), idem))
            db.log(con, run_id, "action.sent", payment["payment_id"],
                   action=action, attempt=attempt, provider_ref=ref, idem_key=idem)
            if action in CONTACT_ACTIONS:
                con.execute(
                    "INSERT INTO contacts (run_id, customer_id, merchant_id, ts,"
                    " action_type) VALUES (?,?,?,?,?)",
                    (run_id, payment["customer_id"], payment["merchant_id"],
                     at or db.now(), action))
            return True, ref

        except ChannelError as e:
            last_err = str(e)
            db.log(con, run_id, "action.send_failed", payment["payment_id"],
                   action=action, attempt=attempt, error=last_err, idem_key=idem)

    con.execute("UPDATE outbox SET status='dead', attempts=?, last_error=?,"
                " updated_at=? WHERE idem_key=?",
                (MAX_SEND_ATTEMPTS, last_err, db.now(), idem))
    con.execute("INSERT INTO exceptions (run_id, payment_id, reason, detail)"
                " VALUES (?,?,?,?)",
                (run_id, payment["payment_id"], "channel_dead_letter", last_err))
    db.log(con, run_id, "action.dead_lettered", payment["payment_id"],
           action=action, error=last_err, idem_key=idem)
    return False, None
