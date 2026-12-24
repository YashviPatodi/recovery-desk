import {readFileSync} from 'node:fs';
import {expect, test} from 'vitest';
import {classify} from '../src/engine/diagnose.js';
import {decide} from '../src/engine/decide.js';
import {incremental, mulberry, rerun, trueValue} from '../src/engine/experiment.js';
import {formatTime, parseTime, planChance, schedule, timingMultiplier} from '../src/engine/timing.js';

const read = path => JSON.parse(readFileSync(new URL(path, import.meta.url)));
const model = read('../public/data/model.json');
const {payments} = read('../public/data/batch.json');
const results = read('../public/data/results.json');
const parity = read('./fixtures/parity.json');

test('every failure message in the data is read the same way as in Python', () => {
  expect(parity.reasons.length).toBeGreaterThan(1000);
  for (const [reason, cause, rule] of parity.reasons) expect({reason, ...classify(reason)}).toMatchObject({reason, cause, rule});
});

test('decisions match Python: odds, value, gates, schedule and choice', () => {
  for (const {in: q, ...want} of parity.cases) {
    const at = `${q.failed_at.slice(0, 11)}${String(q.hour).padStart(2, '0')}${q.failed_at.slice(13)}`;
    const got = decide(model, {
      amount: q.amount_paise, cause: q.cause, method: q.method, tier: q.tier, subscription: q.is_subscription === 1,
      attempt: q.attempt_no, priorFailures: q.prior_failures, priorSuccesses: q.prior_successes,
      priorContacts: q.prior_contacts, optedOut: q.opted_out === 1, reason: q.reason_text, failedAt: parseTime(at),
    }, {adaptive: q.adaptive});
    expect(got.alone).toBeCloseTo(want.p, 9);
    expect(got.chosen.action).toBe(want.chosen);
    expect(got.bestBlocked?.action ?? null).toBe(want.blocked);
    if (want.break_even === null) expect(got.breakEven).toBeNull(); else expect(got.breakEven).toBeCloseTo(want.break_even, 6);
    expect(got.options.map(o => o.action).sort()).toEqual(want.options.map(o => o.action).sort());
    for (const w of want.options) {
      const g = got.options.find(o => o.action === w.action);
      expect(g.tau).toBeCloseTo(w.tau, 9);
      expect(g.ev).toBeCloseTo(w.ev_paise, 3);
      expect([g.attempts, g.cost, g.allowed, g.reason]).toEqual([w.attempts, w.cost_paise, w.allowed, w.block_reason]);
      expect(g.checks).toEqual(w.gates);
      expect(g.plan.map(s => [formatTime(s.at), s.why])).toEqual(w.schedule);
    }
  }
});

test('timing curves match Python', () => {
  for (const [cause, at, failed, reason, want] of parity.timing) {
    // Python measures from the full timestamp but stores attempts to the minute; both sides use the same inputs here.
    expect(timingMultiplier(cause, parseTime(at), parseTime(failed), reason)).toBeCloseTo(want, 9);
  }
});

test('the recorded run reproduces the published headline', () => {
  expect(payments).toHaveLength(2000);
  expect(Math.round(incremental(payments, p => p.recovered))).toBe(407513);
  expect(Math.round(results.fixed.incremental_rupees)).toBe(249788);
});

test('reruns centre near the true value and favour the schedule by cause', () => {
  const random = mulberry(1);
  const [a, f] = ['pa', 'pf'].map(odds => Array.from({length: 400}, () => rerun(payments, odds, random)));
  const mean = xs => xs.reduce((s, x) => s + x, 0) / xs.length;
  expect(trueValue(payments, 'pa')).toBeGreaterThan(trueValue(payments, 'pf') * 1.5);
  // README, RESULTS and the page all call the recorded run lucky and quote these.
  expect(Math.round(trueValue(payments, 'pa') / 1000)).toBe(328);
  expect(Math.round(trueValue(payments, 'pf') / 1000)).toBe(166);
  expect(results.adaptive.incremental_rupees).toBeGreaterThan(trueValue(payments, 'pa'));
  expect(mean(a)).toBeGreaterThan(mean(f) + 100_000);
});

test('no customer gets more than three messages in any seven days, and none after paying', () => {
  const inbox = {};
  for (const p of payments) {
    if (p.via) expect(p.sent).toBe(p.used);
    if (['LINK_WHATSAPP', 'LINK_SMS', 'LINK_EMAIL', 'MANDATE_REAUTH'].includes(p.action)) (inbox[p.customer] ??= []).push(...p.plan.slice(0, p.sent).map(([at]) => parseTime(at)));
  }
  const sent = Object.values(inbox);
  expect(sent.flat()).toHaveLength(results.adaptive.contacts_sent);
  for (const times of sent) for (const t of times) expect(times.filter(u => t - u >= 0 && t - u < 7 * 86_400_000).length).toBeLessThanOrEqual(3);
});

test('the desk prices recorded payments the way the recorded run did', () => {
  for (const p of payments.filter(q => q.alts.length)) {
    const got = decide(model, {amount: p.amount, cause: p.cause, method: p.method, tier: p.tier, subscription: p.sub === 1, attempt: p.try,
      priorFailures: p.prior[0], priorSuccesses: p.prior[1], priorContacts: 0, optedOut: false, reason: p.reason, failedAt: parseTime(p.failed)});
    for (const [action, tau, attempts] of p.alts) {
      const option = got.options.find(o => o.action === action);
      expect(Math.abs(option.tau - tau)).toBeLessThan(0.0002);
      expect(option.attempts).toBe(Math.max(1, attempts));
    }
  }
});

test('success by cause matches Python, including autopay, where the fixed schedule wins', () => {
  // Averages over every hour of 1 to 28 August 2026, computed with recovery_desk/timing.py and outcomes.py.
  for (const [cause, reason, effect, message, byCause, fixed] of [
    ['ISSUER_TRANSIENT', '', 0.34, false, 0.466, 0.018], ['CUSTOMER_FIXABLE', 'insufficient funds', 0.29, true, 0.38, 0.155],
    ['CUSTOMER_FIXABLE', 'otp', 0.29, true, 0.392, 0.255], ['MANDATE_LIMIT', 'mandate', 0.31, true, 0.333, 0.415],
  ]) {
    const mean = adaptive => {
      let sum = 0;
      for (let hour = 0; hour < 28 * 24; hour += 1) {
        const failed = parseTime('2026-08-01T00:30') + hour * 3_600_000;
        sum += planChance(schedule(cause, failed, {adaptive, customerVisible: message, reason}), effect, cause, failed, reason);
      }
      return sum / (28 * 24);
    };
    expect(Math.abs(mean(true) - byCause)).toBeLessThan(0.001);
    expect(Math.abs(mean(false) - fixed)).toBeLessThan(0.001);
  }
});
