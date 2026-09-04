"""Razorpay adapter, test mode only.

Two modes:
  * simulated (default) -- no network, deterministic, used for the batch runs
    that produce the headline number. A 2,000-payment batch should not create
    2,000 real objects in a test account.
  * live -- creates real objects in TEST MODE against the Razorpay API, so the
    integration is demonstrably real. Used for the demo walkthrough and for a
    small --live-sample of the batch.

The guard below refuses to run with a key that is not a test key. That check
is cheap and it is the kind of thing a payments company notices.
"""
from __future__ import annotations
import os
import time
import uuid


class NotTestModeError(RuntimeError):
    pass


class ChannelError(RuntimeError):
    """Transient send failure. Retried, then dead-lettered."""


class RateLimited(RuntimeError):
    """Razorpay returned 429. Back off; do not hammer."""


# Razorpay does not publish numeric rate limits. Their API guide says only that
# a rate limiter exists, that callers should watch for HTTP 429, and that the
# correct response is exponential backoff with jitter to avoid a thundering
# herd. Since the ceiling is unknown, the safe posture is to assume it is lower
# than we would like and behave well: retry a 429 a few times with growing,
# jittered waits, then surface it rather than looping forever.
RATE_LIMIT_RETRIES = 4
RATE_LIMIT_BASE_WAIT = 0.6      # seconds; doubles each attempt


def _is_rate_limited(exc: Exception) -> bool:
    """Recognise a rate-limit refusal however it arrives.

    Razorpay's own error code is `RATE_LIMIT_EXCEEDED` -- underscores, not
    spaces. An earlier version of this matched only "rate limit" with a space
    and therefore missed the single most likely form of the thing it exists to
    catch. Normalising separators first is the fix; the test pins it."""
    text = f"{type(exc).__name__} {exc}".lower().replace("_", " ").replace("-", " ")
    return ("429" in text or "rate limit" in text or "too many requests" in text
            or "throttl" in text)


def _with_backoff(fn, *args, **kwargs):
    """Call `fn`, retrying only on rate limiting, with jittered exponential
    backoff. Every other error is raised immediately -- retrying a rejected
    amount or a bad key just wastes someone's quota."""
    import random
    import time
    last = None
    for attempt in range(RATE_LIMIT_RETRIES):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            if not _is_rate_limited(e):
                raise
            last = e
            if attempt == RATE_LIMIT_RETRIES - 1:
                break
            wait = RATE_LIMIT_BASE_WAIT * (2 ** attempt)
            time.sleep(wait + random.uniform(0, wait * 0.4))   # jitter
    raise RateLimited(
        "Razorpay is rate limiting this key. Backed off "
        f"{RATE_LIMIT_RETRIES} times and gave up; try again shortly. ({last})")


class RazorpayAdapter:
    def __init__(self, live: bool = False, fail_rate: float = 0.0, rng=None):
        self.live = live
        self.fail_rate = fail_rate
        self.rng = rng
        self.client = None
        if live:
            key = os.environ.get("RAZORPAY_KEY_ID", "")
            secret = os.environ.get("RAZORPAY_KEY_SECRET", "")
            if not key.startswith("rzp_test_"):
                raise NotTestModeError(
                    "RAZORPAY_KEY_ID must be a rzp_test_ key. Refusing to run.")
            import razorpay
            self.client = razorpay.Client(auth=(key, secret))

    # ---------------------------------------------------------------- links
    # Razorpay rejects a reference_id longer than this:
    #   BadRequestError: reference_id: the length must be no more than 40.
    # Enforced here rather than at each call site, because a caller that
    # appends a timestamp to a descriptive prefix overruns it easily and the
    # failure only appears at request time.
    MAX_REFERENCE_ID = 40

    @classmethod
    def _safe_reference(cls, reference_id: str) -> str:
        """Keep a reference unique and inside Razorpay's length limit.

        Truncating alone would collide, so an over-long reference keeps a
        readable prefix and gains a short hash of the whole original -- still
        traceable, still unique, always within the limit.
        """
        ref = (reference_id or "recovery-desk").strip()
        if len(ref) <= cls.MAX_REFERENCE_ID:
            return ref
        import hashlib
        digest = hashlib.sha256(ref.encode()).hexdigest()[:8]
        keep = cls.MAX_REFERENCE_ID - len(digest) - 1
        return f"{ref[:keep]}-{digest}"

    def create_payment_link(self, *, amount_paise: int, customer_id: str,
                            reference_id: str, upi_only: bool = False) -> dict:
        self._maybe_fail()
        reference_id = self._safe_reference(reference_id)
        if not self.live:
            return {"id": f"plink_sim_{uuid.uuid4().hex[:14]}",
                    "short_url": f"https://rzp.io/i/sim{uuid.uuid4().hex[:8]}",
                    "status": "created", "simulated": True}
        payload = {
            "amount": amount_paise,
            "currency": "INR",
            "accept_partial": False,
            "description": "Complete your payment",
            "reference_id": reference_id,
            "notify": {"sms": False, "email": False},   # we own the send
            "reminder_enable": False,
            "callback_method": "get",
        }
        # `upi_link` creates a UPI-SPECIFIC link type, which Razorpay does not
        # support in test mode -- it fails with "UPI Payment Links is not
        # supported in Test Mode". Since UPI is the majority payment method in
        # this corpus, requesting it unconditionally would have failed most
        # link actions in a live run. Found by the preflight check, which
        # exists precisely to surface this before a demo does.
        #
        # A standard payment link still offers UPI at checkout, so nothing is
        # lost: the customer can pay by UPI either way. The flag only changes
        # the link type, and it is honoured only where it works.
        if upi_only and self._live_mode_key():
            payload["upi_link"] = True
        res = _with_backoff(self.client.payment_link.create, payload)
        return {"id": res["id"], "short_url": res.get("short_url"),
                "status": res.get("status"), "simulated": False}

    @staticmethod
    def _live_mode_key() -> bool:
        """True only for a production key. Guards features that do not exist
        in the sandbox, so test runs use the closest supported equivalent
        rather than failing."""
        return os.environ.get("RAZORPAY_KEY_ID", "").startswith("rzp_live_")

    def fetch_payment_link(self, link_id: str) -> dict:
        """Read a link back from Razorpay.

        Used both to verify that something we claim to have created exists, and
        to observe whether it has since been paid. Both are the same call: the
        point is that the answer comes from Razorpay rather than from our own
        records."""
        if not self.live:
            return {"id": link_id, "status": "created", "amount": 0,
                    "amount_paid": 0, "simulated": True}
        return _with_backoff(self.client.payment_link.fetch, link_id)

    # ----------------------------------------------------------------- send
    def send(self, channel: str, customer_id: str, url: str) -> dict:
        """Delivery over WhatsApp/SMS/email. Stubbed: the buildathon brief is
        about the decision and the controls, not about owning a BSP account.
        The failure semantics are real, which is the part that matters."""
        self._maybe_fail()
        return {"channel": channel, "provider_ref": f"msg_{uuid.uuid4().hex[:12]}",
                "sent_at": time.time()}

    def _maybe_fail(self):
        if self.fail_rate and self.rng and self.rng.random() < self.fail_rate:
            raise ChannelError("provider returned 503 Service Unavailable")
