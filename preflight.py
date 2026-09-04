#!/usr/bin/env python3
"""Check everything the demo depends on, before the demo depends on it.

Run this immediately before recording. It touches the two Razorpay endpoints
the pitch actually uses, so a bad key, a missing SDK or a sandbox having a bad
morning is something you find out now rather than on take three.

    python preflight.py
"""
from __future__ import annotations

import os
import sys

OK, BAD, WARN = "  [ok]  ", "  [FAIL]", "  [warn]"


def main() -> int:
    failures = 0

    from recovery_desk import config          # noqa: F401  (loads .env)

    print("\n  PREFLIGHT\n  " + "-" * 58)

    # --- credentials -------------------------------------------------------
    key = os.environ.get("RAZORPAY_KEY_ID", "")
    secret = os.environ.get("RAZORPAY_KEY_SECRET", "")
    if not key or not secret:
        print(BAD, "No Razorpay keys. Copy .env.example to .env and fill it in.")
        failures += 1
    elif not key.startswith("rzp_test_"):
        print(BAD, f"Key is not a test key ({key[:9]}…). Refusing to continue.")
        failures += 1
    else:
        print(OK, f"test-mode key loaded  {key[:12]}…{key[-4:]}")

    # --- SDK ---------------------------------------------------------------
    try:
        import razorpay                        # noqa: F401
        print(OK, "razorpay SDK importable")
    except ImportError:
        print(BAD, "razorpay SDK missing.  pip install razorpay")
        failures += 1

    # --- model -------------------------------------------------------------
    try:
        from recovery_desk import uplift
        m = uplift.load()
        print(OK, f"trained model on disk  ({m.name})")
    except Exception as e:
        print(BAD, f"no usable model ({type(e).__name__}).  python tasks.py demo")
        failures += 1

    # --- a batch to talk about ---------------------------------------------
    try:
        from recovery_desk import db, metrics
        con = db.connect(); db.init(con)
        row = db.one(con, "SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1")
        if not row:
            raise RuntimeError("no runs")
        s = metrics.summarise(con, row["run_id"], n_boot=200)
        print(OK, f"batch present  Rs {s['incremental_rupees']:,.0f} incremental, "
                  f"{s['n_treated']} treated / {s['n_control']} control")
    except Exception as e:
        print(BAD, f"no completed run ({type(e).__name__}).  python tasks.py demo")
        failures += 1

    # --- the two live calls the video makes --------------------------------
    if failures == 0:
        try:
            from recovery_desk.razorpay_client import RazorpayAdapter
            a = RazorpayAdapter(live=True)
            # Standard link on purpose: UPI-specific links do not exist in
            # test mode, and a standard link offers UPI at checkout anyway.
            link = a.create_payment_link(amount_paise=100000, customer_id="preflight",
                                         reference_id="preflight", upi_only=False)
            print(OK, f"payment_link.create  {link['id']}")
            back = a.fetch_payment_link(link["id"])
            print(OK, f"payment_link.fetch   status {back.get('status')}")
            print(WARN, "a Rs 1,000 test link was created in your test account; "
                        "harmless, and you can cancel it from the dashboard")
        except Exception as e:
            print(BAD, f"live call failed: {type(e).__name__}: {e}")
            print(WARN, "record without the live beat, or fix this first")
            failures += 1

    print("  " + "-" * 58)
    if failures:
        print(f"  {failures} problem(s). Fix before recording.\n")
    else:
        print("  All clear. Safe to record.\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
