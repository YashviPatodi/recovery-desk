// Port of recovery_desk/explain.py with the policy, gates and T-learner it calls.
import {hourOf, isQuiet, nextSalaryDay, schedule} from './timing.js';

export const NONE = 'NONE';
const COST = {NONE: 0, RETRY_SAME_RAIL: 50, SUGGEST_ALT_METHOD: 0, LINK_WHATSAPP: 65, LINK_EMAIL: 5, LINK_SMS: 20, MANDATE_REAUTH: 65, HUMAN_ESCALATE: 5000};
export const CONTACT_ACTIONS = new Set(['LINK_WHATSAPP', 'LINK_EMAIL', 'LINK_SMS', 'MANDATE_REAUTH']);
export const GOODWILL_PAISE = 1200;
export const WEEKLY_CAP = 3;
const MAX_ATTEMPTS = 3;

/** Python's round(x, 2): exact ties go to the even digit. */
function round2(x) {
  if (!Number.isInteger(x * 8)) return Number(x.toFixed(2));
  const scaled = x * 100;
  const floor = Math.floor(scaled);
  return (scaled - floor === 0.5 ? floor + (floor % 2) : Math.round(scaled)) / 100;
}

function features(p) {
  return {
    method: p.method, tier: p.tier, cause_pred: p.cause,
    log_amount: Math.log10(Math.max(1, p.amount)), hour: hourOf(p.failedAt), attempt_no: p.attempt,
    prior_failures: p.priorFailures, prior_successes: p.priorSuccesses, is_subscription: p.subscription ? 1 : 0,
    prior_contacts: p.priorContacts, hours_since_failure: 0,
    days_to_refresh: round2((nextSalaryDay(p.failedAt) - p.failedAt) / 86_400_000),
  };
}

function armProbability(arm, f) {
  if (!arm.cat) return arm.rate;
  let z = arm.intercept;
  for (const [name, weights] of Object.entries(arm.cat)) z += weights[f[name]] ?? 0;
  for (const [name, [weight, mean, scale]] of Object.entries(arm.num)) z += weight * ((f[name] - mean) / scale);
  return 1 / (1 + Math.exp(-z));
}

function feasible(p) {
  if (p.cause === 'HARD_DECLINE') return [NONE];
  const actions = p.subscription
    ? [NONE, 'MANDATE_REAUTH', 'RETRY_SAME_RAIL', 'LINK_WHATSAPP', 'LINK_EMAIL', 'LINK_SMS']
    : [NONE, 'RETRY_SAME_RAIL', 'LINK_WHATSAPP', 'LINK_EMAIL', 'LINK_SMS'];
  if (!p.subscription && p.attempt === 1) actions.push('SUGGEST_ALT_METHOD');
  if (p.amount >= 500_000) actions.push('HUMAN_ESCALATE');
  return actions;
}

/** Gates in order; the first failure stops the list, as in the audit log. */
export function gates(action, p, sendHour) {
  if (action === NONE) return {allowed: true, reason: null, checks: [['noop', true]]};
  const contact = CONTACT_ACTIONS.has(action);
  const visible = contact || action === 'HUMAN_ESCALATE';
  const rules = [
    ['opt_out', !(visible && p.optedOut), 'opted_out'],
    ['hard_decline_stop', p.cause !== 'HARD_DECLINE', 'hard_decline'],
    ['max_attempts', p.attempt <= MAX_ATTEMPTS, 'max_attempts'],
    ...(contact ? [
      ['contact_frequency', p.priorContacts < WEEKLY_CAP, 'contact_cap'],
      ['quiet_hours', !isQuiet(sendHour), 'quiet_hours'],
      ['merchant_daily_cap', true, 'merchant_cap'],
    ] : []),
  ];
  const checks = [];
  for (const [gate, passed, reason] of rules) {
    checks.push([gate, passed]);
    if (!passed) return {allowed: false, reason, checks};
  }
  return {allowed: true, reason: null, checks};
}

function planFor(action, p, adaptive) {
  if (action === NONE) return [];
  if (action === 'SUGGEST_ALT_METHOD') return [{at: p.failedAt, why: 'in-session switch: only possible before the customer leaves the page'}];
  const plan = schedule(p.cause, p.failedAt, {adaptive, customerVisible: CONTACT_ACTIONS.has(action), reason: p.reason});
  if (action === 'HUMAN_ESCALATE') return plan.length ? plan.slice(0, 1) : [{at: p.failedAt, why: 'immediate'}];
  return plan.slice(0, MAX_ATTEMPTS);
}

/** Score one payment. Money is in paise; `failedAt` is wall-clock ms from timing.parseTime. */
export function decide(model, p, {adaptive = true} = {}) {
  const f = features(p);
  const alone = armProbability(model.arms.NONE, f);
  const options = feasible(p).map(action => {
    const plan = planFor(action, p, adaptive);
    const attempts = action === NONE ? 0 : Math.max(1, plan.length);
    const arm = model.arms[action];
    const tau = action === NONE ? 0 : (armProbability(arm, f) - alone) * arm.trust;
    const send = COST[action] * attempts;
    const goodwill = CONTACT_ACTIONS.has(action) ? GOODWILL_PAISE * attempts : 0;
    const gate = gates(action, p, plan.length ? hourOf(plan[0].at) : hourOf(p.failedAt));
    return {action, tau, attempts, send, goodwill, cost: send + goodwill, ev: tau * p.amount - send - goodwill,
      plan, trust: arm?.trust ?? 1, tried: arm?.n ?? 0, ...gate};
  }).sort((a, b) => b.ev - a.ev);

  const paying = options.filter(o => o.action !== NONE && o.ev > 0);
  const [chosen = options.find(o => o.action === NONE), runnerUp = null] = paying.filter(o => o.allowed);
  return {
    alone, options, chosen, runnerUp,
    bestBlocked: paying.find(o => !o.allowed) ?? null,
    breakEven: chosen.action !== NONE && chosen.tau > 0 ? chosen.cost / chosen.tau / 100 : null,
  };
}
