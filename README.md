# Recovery Desk

A failed-payment recovery agent that decides **who is worth chasing**, restrains
itself while chasing them, and reports **what it actually caused** rather than
what merely happened.

Built for the Razorpay AI Buildathon, **Track 03 - AI Revenue Recovery**.

**[Try it in your browser](https://yashvipatodi.github.io/recovery-desk/)**: price a
failed payment, rerun the controlled experiment, or open any of the 2,000
recorded payments. The site is in `site/` and runs a JavaScript port of the
decision engine, tested against this one.

---

## The result

```
  THE HEADLINE
  incremental        Rs 407,513   95% CI [Rs 312,437, Rs 500,837]
  lift               +23.61 pp    95% CI [+19.54, +27.87]

  FOR CONTRAST, the number everyone else reports
  gross recovered    Rs 583,172  (37.5% of treated payments)
  of which counterfactual (would have recovered anyway): Rs 175,658
  control arm        13.9% recovered with no contact
```

Of 2,000 failed payments, the agent handled 1,582, worth ₹15.2L. It recovered
**₹4.08L more than a randomised control arm that received no intervention at
all**, using 1,166 customer messages. No customer got more than three in any
seven days, counted from what was sent rather than from what the gate decided.

**This run was a lucky one.** The control arm happened to pay less than usual.
Because the world here is simulated, luck can be averaged out, and then the agent
is worth **₹3.28L**, against ₹1.66L for a fixed schedule. Quote that figure if you
quote one. `site/scripts/export_data.py` computes it.

**The gross number is ₹5.83L, and that number is not the achievement.** An
estimated ₹1.76L of it would have recovered on its own. Reporting gross recovery as if the agent
caused it is the standard error in this category - Razorpay, Stripe, Butter,
Gravy and Churnkey all publish gross figures - and the control arm exists to
make that error impossible here.

```bash
pip install -r requirements.txt
python tasks.py demo     # generate -> run -> report -> validate. Offline, no API keys, ~80s
python tasks.py serve    # dashboard on http://localhost:8000
```

Full output from every run, including the head-to-head against the fixed T+3
baseline and the validation table, is in **[RESULTS.md](RESULTS.md)** if you would
rather read the numbers than run the code.

`tasks.py` is the real task runner and works on Windows, macOS and Linux.
`make <target>` delegates to it, so use whichever you prefer -- but `make`
itself is not required, and on Windows it usually is not installed.

---

## Executing for real

When the agent decides to send a payment link, it creates a real one through
Razorpay's Payment Links API in **test mode**, then fetches it back to confirm it
exists. The adapter refuses to start on any key that is not `rzp_test_`.

That second call is the one worth having. The confirmation comes from Razorpay
rather than from this system's own log, and nobody should have to trust a
system's own records for something an outside system can settle.

**Scope, stated plainly: two endpoints, used correctly.** Orders, Subscriptions,
Route, Smart Collect and webhooks are untouched. The decision, the control group,
the gates and the ledger all run with no network at all: `python tasks.py demo`
makes zero API calls.

Razorpay documentation informed the design in three places: the subscription
retry policy (the fixed schedule this system argues against), the error-code
reference (the basis of the cause taxonomy), and Optimizer's routing (so the
project is clear about what it does not claim to beat).

## The interface is a decision explorer, not a dashboard

`python tasks.py serve` opens seven views, ordered by how long a reader has:

| View | Answers |
|---|---|
| **The claim** | One payment, two probabilities, the gap between them. Ten seconds. |
| **Decision Explorer** | Change any variable and watch the recommendation, the arithmetic and the compliance gates recompute live against the trained model. |
| **Why uplift** | Two real payments from the run where ranking by "who will pay" and ranking by expected value disagree. |
| **The money** | Baseline, intervention, incremental, cost - each labelled *estimated*, *assumed*, *derived*, *simulated* or *observed*. |
| **Replay** | Any payment reconstructed from the append-only ledger. |
| **How it works** | One flowchart: the control arm bypassing the pipeline, and the one box where money actually moves. |
| **Workings** | Track 03's bar clause by clause, the Razorpay integration, limitations, defects found. |

Toggling **opted out** in the Explorer strikes through the economically best action
and turns a gate red. That single interaction is the compliance story.

## Three claims

### 1. It decides by uplift, not by response probability

The distinction is the entire project. A **response** model asks *"who will pay
after we contact them?"* and confidently targets people who would have paid
anyway. An **uplift** model asks *"how much does contacting them change the
outcome?"*:

```
τ(x, a) = P(recover | x, do a) − P(recover | x, do nothing)
```

That splits every failure into four groups - **sure things** (recover anyway),
**persuadables** (only recover if you act), **lost causes** (never recover), and
**sleeping dogs** (contacting them makes it worse). Only persuadables are worth
a rupee. A fixed retry cron cannot tell them apart, and neither can a response
model.

The decision rule, with uplift already being a difference so the counterfactual
is not subtracted twice:

```
EV(a) = τ(x, a) · amount − cost(a) · attempts(a) − annoyance(a) · attempts(a)
```

Take the best action; if nothing scores above zero, **do nothing** - which wins
on 98 of 1,582 treated payments, about one in sixteen: dead ends, and customers
who opted out. Then, because contacts are scarce, allocate the batch
greedily by **EV per rupee of cost**, which is the fractional-knapsack solution.

### 2. It restrains itself, and shows the restraint

Six gates evaluated before any action fires - opt-out, hard-decline stop, max
attempts, contact frequency across all of a customer's payments, quiet hours, merchant daily cap - plus stopping
rules and a batch-level circuit breaker. **Every gate evaluation is logged
whether it passes or blocks**, so blocked counts are a reported headline rather
than a hidden detail.

Sends are idempotent by construction: the key is derived from
`(run_id, payment_id, action, attempt_no)`, and uniqueness is enforced by a
database constraint rather than a Python check - with a test that bypasses the
Python path to prove it.

### 3. It proves what it caused

A random 20% of failed payments receive **nothing at all**. Whatever they
recover alone is the honest baseline, and the headline is only the gap above it,
reported with a bootstrap confidence interval rather than a point estimate.

---

## What makes it better than what exists

### Cause-conditional timing vs a fixed cron

Razorpay's documented subscription retry policy:

> *"In a T+3 days cycle, we will retry the payment thrice. That is, once every
> day for 3 days, excluding the date of the charge."*

Three attempts, one a day, fixed - the count, interval and timing are not
merchant-configurable. Stripe runs an adaptive model on the same problem.

The observation this acts on: **when to retry is a function of why it failed.**

| Cause | Physics | Schedule |
|---|---|---|
| Issuer downtime | Minutes. The bank is back in twenty | +20 min, +2 h, next morning |
| Insufficient funds | Calendar. Nothing changes until money arrives | next morning, then **payday**, then one more |
| Auth failure | Hours. Often a mistyped OTP | +90 min, next morning, day three |
| Method mismatch | Immediate. It cannot work, switch rails | +6 min, once |
| Mandate expired | Needs a human | morning, then one reminder |
| Hard decline | Never | **no attempts at all** |

Head to head on the same corpus, same seed, same method (the model is
retrained for each schedule, so the actions it picks differ too):

| Schedule | Incremental | 95% CI | Luck removed | Contacts | Per contact |
|---|---|---|---|---|---|
| **Adaptive (cause-conditional)** | **₹407,513** | ₹312k – ₹501k | **₹327,930** | 1,166 | ₹349 |
| Fixed T+3 (Razorpay's documented policy) | ₹249,788 | ₹157k – ₹338k | ₹166,240 | 1,297 | ₹193 |

```
python tasks.py run       # adaptive
python tasks.py baseline  # fixed T+3
```

**1.6× the incremental recovery in this run, and 2.0× with luck removed, using
fewer contacts.** The gain is timing, not volume: adaptive earns ₹349 per contact
against ₹193. It is not better everywhere: for lapsed mandates the fixed schedule's
three tries usually beat the adaptive plan's two. Retrying an issuer blip a
full day later misses the window; retrying an unfunded account at T+1 and T+2
spends three attempts on an empty balance.

There is a second switch, `--no-timing`, and it is worth being precise about
what it does. It turns off the timing model inside the *outcome simulator*, not
inside the policy, so every attempt then succeeds at full strength no matter
when it was sent. The headline rises to ₹458,366 - which measures how generous
the simulator has become, not how good the policy is. That is exactly why the
comparison above holds the timing model on for both arms. Adaptive versus fixed
under identical assumptions is the only comparison that means anything.

### One shared contact budget

Optimizer decides routing, subscription retries run on their cron, Failed
Payment Recovery sends links - and nothing coordinates them. The same customer
can be retried *and* messaged with no shared answer to "how many times have we
touched this person this week?" Every action here draws from one contact ledger, and attempts
are played in time order across the whole batch, so the answer is always current.

*Based on public documentation. Internal systems may do more than the docs show.*

---

## Answering "your data is synthetic"

It is, and that is stated before anyone has to ask. The uplift matrix in
`outcomes.py` is an assumption - no public payments-recovery dataset exists.

So the **method** is validated separately, on a simulated trial where the
true answer is known:

```
  model                       AUUC    Qini    u@10%   corr(true τ)
  response (naive)         23.4384   0.013   0.0467      0.141
  S-learner (naive)        22.0480   0.012   0.0710      0.129
  S-learner (+interact)   152.0238   0.081   0.1554      0.881
  T-learner               151.9755   0.081   0.1582      0.881
  X-learner               151.8952   0.081   0.1525      0.943
  random targeting        -21.6324  -0.012   0.0293
```

`make validate` runs a randomised trial where the **true individual treatment
effect is known by construction**, so estimates can be checked against truth
rather than merely ranked. Findings:

- The **naive response model** correlates **0.14** with true uplift while looking
  perfectly respectable on conventional metrics. It ranks converters, not
  persuadables - and it targets barely better than random (u@10%: 0.047 vs 0.029).
- **T- and X-learners** reach **0.88 / 0.94**, and recover the true ATE to within
  0.002.
- Uplift targeting delivers **3.4× the incremental recovery** of the response
  model from the same budget (u@10%: 0.158 vs 0.047).

**A precise finding, stated because it contradicts the usual advice:** the naive
S-learner fails at 0.13, but an S-learner *with treatment × feature interactions*
reaches 0.881 - matching the T-learner. S-learners do not fail because they are
S-learners. They fail when the treatment term cannot express heterogeneity.
`make learners` locates where that boundary sits on this corpus.

Same harness, real randomised incrementality data (~14M rows, needs network):

```bash
python tasks.py validate-criteo
```

---

## Try it

```bash
python tasks.py demo              # everything, offline, fixed seed
python tasks.py baseline          # the T+3 cron, for comparison
python tasks.py validate          # uplift machinery vs known ground truth
python tasks.py validate-criteo   # same harness, real RCT data
python tasks.py learners          # S vs T vs X, and where each breaks
python tasks.py schedules         # adaptive vs fixed timing, side by side
python tasks.py serve             # dashboard at localhost:8000
python tasks.py --list            # all targets
python tasks.py test              # 72 fast tests
python tasks.py test-all          # 76, including slow reproducibility runs

python -m recovery_desk.cli trace pay_b7000002    # full audit trail, one payment
python -m recovery_desk.cli run --llm             # LLM cause fallback
python -m recovery_desk.cli run --live            # real Razorpay TEST API
python -m recovery_desk.cli run --learner x       # swap the estimator
python -m recovery_desk.cli run --no-timing       # ablate the timing assumptions
```

`--live` refuses to start unless `RAZORPAY_KEY_ID` begins with `rzp_test_`.

---

## Five defects found, and how

**The weekly message limit only worked within one payment.** Contacts were counted
once, before anything had been sent, so a customer with several failed payments
got a full plan for each: 103 of 355 customers were sent more than three messages
in a week, while this README claimed zero violations. Contacts were also stamped
with the time the script ran, so the merchant's daily cap could never fire, and a
plan carried on after the customer had paid. The whole batch now plays in time
order, messages stop once a payment comes back, and the report counts violations
from the sent messages. Messages fell from 1,596 to 1,166. The restraint has a
price: with luck removed the agent went from ₹381,155 to ₹327,930. The circuit
breaker had a related hole: it was only checked after a successful send, so a
completely dead channel would never have tripped it.

**The executor sent once while the cost model charged for three.** The plan, the
price and the ledger disagreed - 544 WhatsApp decisions, 544 outbox rows, but a
simulator running three attempts. Fixed by executing the schedule attempt by
attempt with the gates re-checked before each send, which is also what a contact
cap means in practice. Planned and fired attempt counts are now both recorded.

**One action could never be chosen.** `HUMAN_ESCALATE` was absent from the
randomised exploration, so the estimator had no data, returned an uplift of
exactly zero, and lost every comparison - selected zero times, ever. An
unexplored action is invisible to an uplift model, not neutral. Exploration now
samples from each payment's feasible set.

**A thin arm asserted a 75-point uplift** off a few hundred selected rows - three
times the largest effect in the generative model. Estimates are now shrunk toward
zero in proportion to how often an action has actually been tried, and the
Explorer shows that shrinkage on every option.

**Opt-out was blocking silent retries.** Opting out means "do not contact me", not
"do not process the payment I already authorised". Caught by the Explorer in the
most direct way possible: setting the flag greyed out a background retry.

## Two bugs the earlier diagnostics caught

Both were found by looking at the uplift decile chart rather than the headline,
which is the argument for building the diagnostic at all.

**1. The quiet-hours gate judged the wrong timestamp.** It checked the hour the
payment *failed*, not the hour the attempt was *scheduled to fire* - and the
scheduler already defers customer-visible attempts out of quiet hours. So the
gate was rejecting attempts that were never going to run at night. It bit
hardest on exactly the highest-uplift payments (`CUSTOMER_FIXABLE` cases wanting
a WhatsApp), because those are the ones that need a contact rather than a silent
retry. Symptom: the top decile showed **+0.10** observed uplift against a
predicted **+0.37**, while every middle decile beat it. After the fix, quiet-hour
blocks went 123 → 0 and the top decile read **+0.37**. AUUC 13.9 → 23.7.

**2. Runs were not reproducible.** The `contacts` table accumulated across runs,
so a second run with the same seed saw different fatigue counts and made
different decisions - which would have made the README's reproducibility claim
false. Contact lookups are now scoped to the run, and
`test_same_seed_twice_gives_identical_results` pins it.

---

## Limitations

Stated plainly, because the alternative is being asked about them.

- **The uplift matrix in `outcomes.py` is assumed, not measured.** The *level* of
  recovery is not a forecast of production. The treated-vs-control *comparison*
  is internally valid - both arms come from the same generator and the control
  arm's uplift is zero by construction - and the *method* is validated
  independently above. Failure-rate distributions are anchored to Razorpay's
  published India benchmarks; the causal effect sizes are not.
- **Timing curves are assumptions too.** `--no-timing` ablates them entirely so
  the value of believing them can be measured rather than asserted.
- **Message delivery is stubbed.** Owning a WhatsApp BSP account is not the
  interesting part; the failure semantics - retry, dead-letter, circuit break  -
  are real.
- **The annoyance cost (₹12/contact) is a judgement, not a measurement.** It
  alone determines how many people get messaged, so it lives in `config.py`
  where it can be argued with.
- **Contacts are scoped to a run**, so a re-run is a clean replay of the same
  batch. Production would read an unscoped rolling contact history; the scope
  is what makes an experiment an experiment, and
  `tests/test_reproducibility.py` pins it.
- **Messages can still reach people who pay on their own.** The simulator does not
  say when an unprompted payment happens, so the plan carries on: 202 of the 1,166
  messages. They count towards every cap.
- **Silent retries are optimistic.** 530 of the 821 were on one-off payments, which
  in practice usually need the customer to approve again.
- **Single-touch per payment.** Multi-touch sequencing across days is a
  contextual-bandit problem and is out of scope; the scheduler runs a sequence
  within one action, not a policy across actions.
- **Not built:** B2B receivables, voice recovery, a merchant-facing config UI.
  Each was cut deliberately to keep one loop measurable rather than three
  sketched.

---

## Layout

```
recovery_desk/
  config.py          every policy constant, in one place, arguable
  generate.py        synthetic corpus + hidden truth (separate table, never read by the policy)
  diagnose.py        rules first, LLM only for the free-text residue
  uplift.py          S / T / X-learners behind one interface
  evaluation.py      Qini, AUUC, uplift@k, decile tables - from the definition
  policy.py          EV scoring on uplift + budget allocation
  timing.py          cause-conditional schedules vs the fixed T+3 baseline
  gates.py           six gates and the stopping rules
  execute.py         outbox, idempotency, retry, dead-letter
  razorpay_client.py test-mode adapter (refuses non-test keys)
  outcomes.py        the world's response - the ONLY reader of ground truth
  runner.py          orchestration, arm assignment, circuit breaker
  metrics.py         incremental lift + bootstrap CI
  datasets.py        RCTs: synthetic (known truth), Criteo, Hillstrom
  validate.py        the answer to "your data is synthetic"
  api.py             read-only JSON API
  dashboard/         single-page operator view
tests/               76 tests: gates, contact limits, idempotency, policy, uplift, evaluation,
                     timing, validation, reproducibility, migration, live API
```

See `ARCHITECTURE.md` for the design decisions and what breaks at 100×.


---

## A note on visual design

Colours are taken from [Blade](https://github.com/razorpay/blade), Razorpay's
open-source design system, converted from its HSL tokens - azure `#1364F1`,
emerald `#009954`, crimson `#D01E11`, cider `#E05E00`, navy `#041D48`. The
categorical pair used in charts passes lightness-band, chroma-floor,
colour-vision-deficiency separation and contrast checks against the white surface.

This is an independent Buildathon submission and says so in the header. It carries
no Razorpay logo and does not present itself as a Razorpay product.

---

## Author

Built by **Yashvi Patodi** for the Razorpay AI Buildathon, Track 03  -
AI Revenue Recovery.
