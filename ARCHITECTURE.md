# Architecture

## Data flow

```
  payments (observable)                    ground_truth (hidden)
        |                                          |
        v                                          |  never read on the
   diagnose.classify  --> cause_pred               |  decision path
        |                                          |
        v                                          |
   uplift.tau(x, a)  --> τ per feasible action     |
        |                                          |
        v                                          |
   timing.schedule(cause) --> attempt plan, n      |
        |                                          |
        v                                          |
   policy.score  --> EV = τ·amount − cost·n        |
        |                                          |
        v                                          |
   policy.allocate --> greedy by EV/rupee, budget-capped
        |                                          |
        v                                          |
   gates.evaluate --(blocked)--> decision row, action = NONE
        | allowed                                  |
        v                                          |
   execute.enqueue --> outbox (UNIQUE idem_key) --> RazorpayAdapter
        |                                          |
        v                                          v
   outcomes.realise_sequence  <---------------------  (reads ground_truth here,
        |                                             and only here, strictly
        v                                             after the decision is
   outcomes table --> metrics.summarise               committed)
        |
        v
   incremental lift + bootstrap CI

  every arrow also appends an immutable row to ledger_events
```

## The decisions, and what was rejected

### Uplift, not response

Scoring on `P(recover | action)` targets people who would have recovered
anyway - they look exactly like successful outcomes, so a response model ranks
them first. Scoring on `τ = P(recover | do a) − P(recover | do nothing)` targets
persuadables instead.

The cost of getting this wrong is quantified in `make validate`: the response
model correlates **0.14** with true uplift and targets barely better than random
(uplift@10%: 0.047 vs 0.029 random), while the T-learner reaches **0.88** and
0.158. **3.4× the incremental recovery from the same budget.**

### T-learner as the default, and the precise reason

Three meta-learners are implemented so the choice can be argued rather than
asserted:

- **S-learner** - one model, action as a feature.
- **T-learner** - one outcome model per arm. No shared regularisation across
  arms, at the cost of sample efficiency. **Default.**
- **X-learner** - T-learner, then model the imputed individual effects and blend
  by propensity. Best when arms are imbalanced, which they become the moment a
  real policy stops randomising uniformly. Recovers true τ best (0.943).

The usual advice is "S-learners shrink uplift toward zero." **On this corpus
that is false, and the code says so** - `make learners` reports an S/T ratio of
0.996, because the S-learner here carries an explicit `action × cause`
interaction and therefore *can* express heterogeneity.

The real mechanism is isolated in `make validate`: an S-learner with treatment
entering **additively** scores 0.129, while the same S-learner **with
interactions** scores 0.881 - matching the T-learner exactly. S-learners do not
fail because they are S-learners. They fail when the treatment term cannot
express heterogeneity. The T-learner remains the default because it gets this
right structurally rather than by remembering to add an interaction.

### Randomised exploration in the training log

The history corpus is generated under a policy that randomises its action
choice. That randomisation is what makes each action's effect identifiable.
Training on logs from a deterministic incumbent would produce a model that has
never observed the counterfactual and cannot estimate it - the difference
between a model and a superstition.

Honest framing: uniform randomisation is unrealistic for a production incumbent.
This is an exploration log, not a claim about what Razorpay does.

### Timing as a first-class decision

`when` is not a scheduling detail, it is part of the action. Three physics are
modelled, and the outcome simulator honours them, so the schedule comparison
measures something rather than asserting it:

- **Issuer downtime** decays fast (e-folding ≈ 8 h). A day later the window is
  gone and the customer has bought elsewhere.
- **Insufficient funds** is a step function, not a decay. An attempt into an
  unfunded account is worth ~15% of one after payday.
- **Everything else** decays mildly.

`--no-timing` ablates the term entirely, so the value of believing these curves
is itself measurable.

### `NONE` is an action

Scored alongside every other option; wins on about one treated payment in sixteen.
A recovery agent that always acts is not an agent, it is a mailing list.

### Costs are charged per attempt, not per decision

A three-attempt schedule costs three sends. Pricing it once would make every
schedule look cheaper the longer it ran - and would quietly bias the whole
system toward harassment.

### Idempotency in the database, not in Python

`idem_key = sha256(run_id | payment_id | action | attempt_no)` is derived, not
random, so replaying a crashed run produces the same keys and the insert fails.
The check-then-insert in `execute.enqueue` is only an optimisation;
`tests/test_idempotency.py` bypasses the Python path entirely and asserts the
constraint still refuses.

### Gate evaluations logged on pass and on block

A blocked action is evidence the constraints are real, so blocked counts are a
headline (23 opt-outs before anything is sent, then 115 plans cut short by the
weekly message limit) rather than something swallowed.

### The batch plays in time order, not payment by payment

A customer with three failed payments has one inbox. Processing payments one at a
time meant each was checked against a contact count taken before anything had been
sent. `runner._play` sorts every attempt in the batch by when it is due, so the
gate sees every message already sent. Each payment has its own random stream, so
the order cannot change anyone's luck.

### Circuit breaker at batch level, not just message level

Per-message retry handles a flaky send. It does not handle a dead provider - it
burns the customer list three times faster. Above a 25% send-failure rate the
run halts and the remainder is written to `exceptions`.

### Qini implemented from the definition

`evaluation.py` implements the Qini curve directly rather than importing it, so
the number can be explained under questioning:

```
qini(k) = Y_t(k) − Y_c(k) · N_t(k)/N_c(k)
```

The rescaling term makes the difference an incremental count rather than an
artefact of unequal arms. `tests/test_evaluation.py` cross-checks sign and
ordering against `scikit-uplift`, and skips rather than fails when that optional
dependency is absent.

### Two bugs the diagnostics caught

Both were found in the uplift decile chart, not the headline -- which is the
argument for building the diagnostic at all.

**The quiet-hours gate judged the wrong timestamp.** It read the hour the
payment *failed* rather than the hour the attempt was *scheduled to fire*, and
`timing.schedule` already defers customer-visible attempts out of quiet hours.
The gate was therefore rejecting attempts that would never have run at night,
and it bit hardest on the highest-uplift population (`CUSTOMER_FIXABLE` cases
wanting a contact rather than a silent retry). The symptom was a non-monotone
top decile: predicted +0.37, observed +0.10. After the fix, quiet-hour blocks
went 123 -> 0, the top decile read +0.37, and AUUC went 13.9 -> 23.7.

**Runs were not reproducible.** The `contacts` table accumulated across runs, so
a second run with the same seed saw different fatigue counts and diverged.
Contact lookups are now scoped to `run_id`; production would read an unscoped
rolling history, and the scope is what makes an experiment an experiment.

### Scoring the holdout

Control-arm payments are scored and then deliberately not acted on. That is not
a leak -- arms are assigned before scoring, and a control unit's score never
reaches the executor. It is what keeps the ranking falsifiable: asking "do the
payments this model ranked highest actually show the biggest treated-minus-
control gap?" requires scores on both sides of the comparison. Scoring only the
treated arm would leave the model's central claim untestable.

## What breaks at 100×

| Bottleneck | Now | At 1M payments/day |
|---|---|---|
| Per-payment LLM calls | fine - residue only, ~21% | batch classify, cache by reason-hash; reason strings repeat heavily |
| Per-action τ inference | 7 forward passes per payment | vectorise across the batch; one matrix multiply per action |
| Synchronous execution in the run loop | fine at 2k | the outbox already exists - move to a worker pool consuming it |
| SQLite single writer | fine | Postgres; ledger partitioned by day, decisions by merchant |
| T-learner refit per run | 20k rows, ~4 s | offline daily training, versioned artefact; `learner` is already on every ledger row |
| Contact-window lookups | one query per payment | materialised per-customer counter with a TTL |
| Bootstrap CI at 2,000 resamples | ~1 s | subsample, or a closed-form interval once n is large enough that skew stops mattering |
| Thin arms as the action set grows | falls back to the arm's base rate and **names the arm** in `thin_arms` | pooled hierarchical prior, or drop the arm from the feasible set |

## Ledger

`ledger_events(seq, ts, run_id, payment_id, event_type, payload)` - append only.
Nothing in the codebase issues an UPDATE or DELETE against it. Mutable state
(`outbox.status`) lives in its own table, and every transition is *also* written
to the ledger, so the ledger remains the source of truth for audit even though
it is not the source of truth for execution.

Event types: `run.started`, `model.trained`, `arms.assigned`, `budget.allocated`,
`decision`, `action.sent`, `action.send_failed`, `action.duplicate_suppressed`,
`action.already_sent`, `action.dead_lettered`, `outcome`, `run.halted`,
`run.finished`.

## Safety posture

- Test-mode keys only; the adapter refuses any key not prefixed `rzp_test_`.
- No real personal data anywhere. The corpus is generated.
- Every money-adjacent action is gated, bounded, idempotent, and logged.
- Opt-out is the first gate checked and overrides every other consideration,
  including expected value.
- `datasets.load` raises on an unknown name rather than falling back to
  synthetic data - a silent fallback would make the validation claim false.
