# Results

Every number below is produced by the code in this repository. Nothing here is
typed in by hand.

```bash
pip install -r requirements.txt
python tasks.py demo       # regenerates run 1, about 80 seconds, no API keys
python tasks.py baseline   # regenerates run 2
```

The pipeline is seeded and deterministic. Running `python tasks.py demo` on a
different machine reproduces run 1 exactly, down to the action counts and the
cause-classification accuracy. That is the point of committing a seed rather than
committing a database: you can check the number instead of trusting it.

`tests/test_reproducibility.py` asserts this.

## About the committed database

`data/recovery.db` is committed so the numbers can be inspected without running
anything. It holds the headline run, generated on the author's machine, and its
run id is `run_20261224114720_8c2cbf`.

The report printed under **run 1** below carries a different run id, because it
was produced by generating the data again from scratch. Every figure is identical: 1,582 treated and 418 control, 3,373 actions,
2,705 attempts, 1,166 contacts, 79.1% cause accuracy, Rs 407,513 incremental. The
run id is a timestamp and is the only thing that differs.

That is the reproducibility claim, shown rather than asserted. Runs 2 and 3 are
reproduced by the commands above.

The data is synthetic throughout. The only rows that touched Razorpay are five
payment links created in **test mode**, under the run id `live_explorer`, from
the Decision Explorer. No real money and no customer data exists anywhere in
this file.

---

## How much of this is luck

One run is one roll of the dice, and these runs came out high: the control arm
happened to pay less than usual. The simulator's odds are known, so the batch can
be replayed many times and the luck averaged out:

| Schedule | This run | Luck removed |
|---|---|---|
| Adaptive | Rs 407,513 | **Rs 327,930** |
| Fixed T+3 | Rs 249,788 | **Rs 166,240** |

`python site/scripts/export_data.py` prints the right-hand column. It first checks
that its replay matches the recorded run on every payment.

These figures replace an earlier run (Rs 300,688 and Rs 173,506). That engine
applied the weekly message limit to each payment separately and kept messaging
after a customer had paid. With luck removed it was worth Rs 381,155. Obeying
the limit, and counting how each extra message wears a customer out across all
their payments, costs about Rs 53,000 and saves 430 messages.

---

## 1. Adaptive schedule, the headline run

```
  RECOVERY DESK  ---  batch report
  --------------------------------------------------------------
  run                run_20261224114724_a5b530
  estimator          T-learner   schedule: adaptive (cause-conditional)
  arms               1582 treated / 418 control
  failed volume      Rs 1,520,293 (treated arm)

  THE HEADLINE
  incremental        Rs 407,513   95% CI [Rs 312,437, Rs 500,837]
  lift               +23.61 pp   95% CI [+19.54, +27.87]
  significant        yes

  FOR CONTRAST, the number everyone else reports
  gross recovered    Rs 583,172  (37.5% of treated payments)
  of which counterfactual (would have recovered anyway): Rs 175,658
  control arm        13.9% recovered with no contact

  COST AND CONTROLS
  actions executed   3373  (retries + contacts)
  attempts run       2705  (scheduled retries within actions)
  customer contacts  1166  (the ones that cost goodwill)
  contacts/recovery  1.97
  incremental/contact Rs 349
  blocked by gates   23  {'opted_out': 23}
  plans cut short    117  {'channel_dead_letter': 2, 'contact_cap': 115}
  over weekly cap    0 of 355 customers contacted
  dead-lettered      2
  exceptions         2
  cause accuracy     79.1%

  ACTION MIX (treated arm)
    RETRY_SAME_RAIL      821
    LINK_WHATSAPP        474
    MANDATE_REAUTH       135
    NONE                 98
    SUGGEST_ALT_METHOD   54
```

---

## 2. Fixed T+3, the documented Razorpay baseline

Same corpus, same seed, same method. The retry schedule changes, and the model is
retrained on it, so the actions it picks change too.

```
  RECOVERY DESK  ---  batch report
  --------------------------------------------------------------
  run                run_20261224114720_e04a78
  estimator          T-learner   schedule: fixed T+3
  arms               1582 treated / 418 control
  failed volume      Rs 1,520,293 (treated arm)

  THE HEADLINE
  incremental        Rs 249,788   95% CI [Rs 157,066, Rs 338,156]
  lift               +11.91 pp   95% CI [+7.88, +15.96]
  significant        yes

  FOR CONTRAST, the number everyone else reports
  gross recovered    Rs 425,447  (25.8% of treated payments)
  of which counterfactual (would have recovered anyway): Rs 175,658
  control arm        13.9% recovered with no contact

  COST AND CONTROLS
  actions executed   2483  (retries + contacts)
  attempts run       2076  (scheduled retries within actions)
  customer contacts  1297  (the ones that cost goodwill)
  contacts/recovery  3.18
  incremental/contact Rs 193
  blocked by gates   26  {'opted_out': 26}
  plans cut short    179  {'channel_dead_letter': 2, 'contact_cap': 177}
  over weekly cap    0 of 356 customers contacted
  dead-lettered      2
  exceptions         2
  cause accuracy     79.1%

  ACTION MIX (treated arm)
    SUGGEST_ALT_METHOD   496
    LINK_WHATSAPP        422
    NONE                 237
    RETRY_SAME_RAIL      232
    MANDATE_REAUTH       158
    LINK_SMS             37
```

**Read this next to run 1.** Adaptive earns Rs 349 per customer contact against
Rs 193, and gets there using 1,166 contacts instead of 1,297. The gain comes from
retrying at the right moment for the cause, not from contacting more people.

---

## 3. Timing model disabled, an ablation worth reading carefully

`--no-timing` switches off the timing model inside the *outcome simulator*, not
inside the policy. Every attempt then lands at full strength no matter when it
was sent, so the headline goes **up**:

```
  RECOVERY DESK  ---  batch report
  --------------------------------------------------------------
  run                run_20261224114720_e46599
  estimator          T-learner   schedule: adaptive (cause-conditional)
  arms               1582 treated / 418 control
  failed volume      Rs 1,520,293 (treated arm)

  THE HEADLINE
  incremental        Rs 458,366   95% CI [Rs 363,075, Rs 556,217]
  lift               +27.97 pp   95% CI [+23.84, +32.50]
  significant        yes

  FOR CONTRAST, the number everyone else reports
  gross recovered    Rs 634,024  (41.8% of treated payments)
  of which counterfactual (would have recovered anyway): Rs 175,658
  control arm        13.9% recovered with no contact

  COST AND CONTROLS
  actions executed   3091  (retries + contacts)
  attempts run       2486  (scheduled retries within actions)
  customer contacts  1422  (the ones that cost goodwill)
  contacts/recovery  2.15
  incremental/contact Rs 322
  blocked by gates   33  {'opted_out': 33}
  plans cut short    213  {'channel_dead_letter': 2, 'contact_cap': 211}
  over weekly cap    0 of 390 customers contacted
  dead-lettered      2
  exceptions         2
  cause accuracy     79.1%

  ACTION MIX (treated arm)
    LINK_WHATSAPP        698
    RETRY_SAME_RAIL      617
    NONE                 108
    MANDATE_REAUTH       90
    SUGGEST_ALT_METHOD   69
```

Rs 458,366 measures how generous the simulator has become, not how good the
policy is. It is included because leaving it out would make run 1 look better
than the evidence supports, and because it is the reason runs 1 and 2 are both
measured with the timing model on.

---

## 4. Does the method work at all?

The corpus above is synthetic, so its uplift matrix is an assumption. The method
is therefore validated separately, on a randomised trial where the true
individual treatment effect is known by construction:

```

  UPLIFT VALIDATION  ---  dataset: synthetic-rct
  ------------------------------------------------------------------------
  rows 40,000   test 14,000   observed ATE +0.0559   true ATE +0.0601

  model                       AUUC    Qini    u@10%    u@30%  corr(tau)   ATE err
  ------------------------------------------------------------------------
  response (naive)         23.4384   0.013   0.0467   0.0692      0.141       n/a
  S-learner (naive)        22.0480   0.012   0.0710   0.0513      0.129   -0.0019
  S-learner (+interact)   152.0238   0.081   0.1554   0.1423      0.881   -0.0017
  T-learner               151.9755   0.081   0.1582   0.1426      0.881   -0.0016
  X-learner               151.8952   0.081   0.1525   0.1354      0.943   -0.0018
  random targeting        -21.6324  -0.012   0.0293   0.0437

  corr(tau) is the correlation between each model's score and the TRUE
  individual treatment effect. ATE err is shown only for models whose
  score is an effect estimate; the response model outputs P(convert),
  so an ATE error would be a category error. Its ranking is still scored.

  citation: generated locally; true tau known by construction
```

`corr(tau)` is the correlation between a model's score and the true individual
effect. A conventional response model reaches 0.14 while looking respectable on
ordinary metrics: it ranks people who convert, not people the contact changes.
The T-learner reaches 0.88 and the X-learner 0.94.

---

## What is not in this repository

- **The ledger export, the CSVs and the trained model.** They are rebuilt by
  `python tasks.py demo` in about eighty seconds.
- **API keys.** `.env` is ignored. `.env.example` shows the shape.
