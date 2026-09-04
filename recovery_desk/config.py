"""Central configuration. Every number the policy depends on lives here so the
panel can see the assumptions in one place instead of hunting through code."""
from __future__ import annotations
import os
from dataclasses import dataclass, field


def _load_dotenv() -> None:
    """Read .env into the environment if it has not been loaded already.

    `python-dotenv` was listed as a dependency and never actually called, so a
    .env file sitting next to the project was silently ignored and every
    Razorpay call reported missing credentials that were right there on disk.
    Loading it here means every entry point gets it -- CLI, API and tests --
    because everything imports config.

    Existing environment variables always win: an explicitly exported key must
    override a file, never the other way round.
    """
    path = os.environ.get("RD_DOTENV", ".env")
    if not os.path.exists(path):
        return
    try:
        from dotenv import load_dotenv
        load_dotenv(path, override=False)
        return
    except ImportError:
        pass
    # Tiny fallback so the project does not depend on python-dotenv being
    # installed just to read six lines of KEY=value.
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key, val = key.strip(), val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
    except OSError:
        pass


_load_dotenv()

DB_PATH = os.environ.get("RD_DB", "data/recovery.db")

# ---------------------------------------------------------------- causes
# Actionable cause taxonomy. Not the same thing as the gateway error code:
# many codes map to the same action, and one code can mean different things
# depending on method and attempt history.
CAUSES = [
    "ISSUER_TRANSIENT",   # bank/gateway side, retry works
    "CUSTOMER_FIXABLE",   # funds, wrong PIN, expired card
    "METHOD_MISMATCH",    # method unsupported/blocked, route elsewhere
    "MANDATE_LIMIT",      # autopay mandate revoked / limit exceeded
    "HARD_DECLINE",       # will never succeed. stop.
]

# ---------------------------------------------------------------- actions
NONE = "NONE"
RETRY_SAME_RAIL = "RETRY_SAME_RAIL"
SUGGEST_ALT_METHOD = "SUGGEST_ALT_METHOD"
LINK_WHATSAPP = "LINK_WHATSAPP"
LINK_EMAIL = "LINK_EMAIL"
LINK_SMS = "LINK_SMS"
MANDATE_REAUTH = "MANDATE_REAUTH"
HUMAN_ESCALATE = "HUMAN_ESCALATE"

ACTIONS = [NONE, RETRY_SAME_RAIL, SUGGEST_ALT_METHOD, LINK_WHATSAPP,
           LINK_EMAIL, LINK_SMS, MANDATE_REAUTH, HUMAN_ESCALATE]

# Actions that consume a customer contact (and therefore fatigue budget).
CONTACT_ACTIONS = {LINK_WHATSAPP, LINK_EMAIL, LINK_SMS, MANDATE_REAUTH}

# Marginal cost of taking an action, in paise. Comms costs are the real
# per-message rates rounded; HUMAN_ESCALATE prices ~2 minutes of ops time.
ACTION_COST_PAISE = {
    NONE: 0,
    RETRY_SAME_RAIL: 50,
    SUGGEST_ALT_METHOD: 0,
    LINK_WHATSAPP: 65,
    LINK_EMAIL: 5,
    LINK_SMS: 20,
    MANDATE_REAUTH: 65,
    HUMAN_ESCALATE: 5000,
}

# ------------------------------------------------------- policy constants
# Fraction of a recovered payment that counts as value created. 1.0 treats
# recovered GMV as the objective (the merchant's view). Set below 1.0 to
# optimise contribution margin instead; the policy is unchanged.
VALUE_FRACTION = 1.0

# Annoyance cost charged per contact on top of the send cost. This is what
# stops the agent from spamming a customer over a small ticket, and it is the
# single most consequential assumption in the whole policy -- it alone decides
# how many people get messaged. Rs 12 per unsolicited contact is a judgement
# call, not a measurement: it prices the goodwill spent on someone who did not
# need to hear from you. Stated here rather than buried, and worth sensitivity
# testing (see `make demo` with ANNOYANCE overridden).
ANNOYANCE_COST_PAISE = 1200

# Each prior contact in the fatigue window multiplies the uplift of the next
# one by this factor. Third message to the same person is worth ~half the first.
FATIGUE_DECAY = 0.72

# Contact budget as a fraction of batch size. Forces the policy to allocate
# rather than treat every payment, which is the whole point.
CONTACT_BUDGET_FRAC = 0.55

# ------------------------------------------------------------ gate limits
MAX_CONTACTS_PER_CUSTOMER_WEEK = 3
MAX_ATTEMPTS_PER_PAYMENT = 3
QUIET_HOURS = (22, 8)          # no contact 22:00 -> 08:00 local
MERCHANT_DAILY_CONTACT_CAP = 400
CHANNEL_FAILURE_CIRCUIT_BREAKER = 0.25  # halt batch if >25% of sends fail

# --------------------------------------------------------------- run mode
@dataclass
class RunConfig:
    seed: int = 7
    control_frac: float = 0.2
    live_razorpay: bool = False   # set True to hit test-mode API for real
    use_llm: bool = False
    inject_channel_failure: bool = True  # demo the graceful-failure path
    fatigue_window_days: int = 7

    # 's' | 't' | 'x'. Default T-learner: the S-learner's shared
    # regularisation shrinks uplift toward zero (see uplift.compare_learners
    # and `cli learners`), and that shrinkage is a bias, not a tuning knob.
    learner: str = "t"

    # True  -> cause-conditional schedules (timing.ADAPTIVE)
    # False -> Razorpay's documented fixed T+3 cron, as the baseline
    adaptive_schedule: bool = True

    # Disables the timing term in the outcome model entirely, so the value of
    # believing the timing assumptions can itself be measured.
    use_timing: bool = True

    notes: str = ""
