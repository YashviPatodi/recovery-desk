import {readFileSync} from 'node:fs';
import {expect, test} from 'vitest';
import {classify} from '../src/engine/diagnose.js';
import {decide} from '../src/engine/decide.js';
import {incremental, mulberry, rerun, trueValue} from '../src/engine/experiment.js';
import {formatTime, parseTime, timingMultiplier} from '../src/engine/timing.js';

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
  expect(Math.round(incremental(payments, p => p.recovered))).toBe(300688);
  expect(Math.round(results.fixed.incremental_rupees)).toBe(173506);
});

test('reruns centre near the true value and favour the schedule by cause', () => {
  const random = mulberry(1);
  const [a, f] = ['pa', 'pf'].map(odds => Array.from({length: 400}, () => rerun(payments, odds, random)));
  const mean = xs => xs.reduce((s, x) => s + x, 0) / xs.length;
  expect(trueValue(payments, 'pa')).toBeGreaterThan(trueValue(payments, 'pf') * 1.5);
  expect(mean(a)).toBeGreaterThan(mean(f) + 100_000);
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
