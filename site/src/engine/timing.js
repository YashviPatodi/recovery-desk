// Port of recovery_desk/timing.py and the timing curves in outcomes.py.
// Wall-clock times are held as UTC milliseconds, so no browser timezone can shift them.
const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const SALARY_DAYS = [1, 2, 7, 30, 31];
const [QUIET_FROM, QUIET_TO] = [22, 8];

export const parseTime = text => Date.parse(`${text.slice(0, 16)}:00Z`);
export const formatTime = ms => new Date(ms).toISOString().slice(0, 16);
/** Move a time to another date. A date outside 2000 to 2100, such as a mistyped year, leaves it unchanged. */
export const onDate = (ms, date) => (/^20\d\d-\d\d-\d\d$/.test(date) && parseTime(date + formatTime(ms).slice(10))) || ms;
export const hourOf = ms => new Date(ms).getUTCHours();
const atHour = (ms, hour) => new Date(ms).setUTCHours(hour, 0, 0, 0);
export const isQuiet = hour => hour >= QUIET_FROM || hour < QUIET_TO;

const rel = (hours, why) => ({why, at: failed => failed + hours * HOUR});
const clock = (hour, delay, why) => ({why, at: failed => {
  const earliest = failed + delay * HOUR;
  const when = atHour(earliest, hour);
  return when < earliest ? when + DAY : when;
}});
const refresh = (index, why) => ({why, at: failed => nextSalaryDay(failed, index)});

export function nextSalaryDay(after, index = 1) {
  let found = 0;
  for (let i = 1; i <= 90; i += 1) {
    const day = after + i * DAY;
    if (SALARY_DAYS.includes(new Date(day).getUTCDate()) && (found += 1) >= index) return atHour(day, 10);
  }
  return atHour(after + 30 * index * DAY, 10);
}

const ADAPTIVE = {
  ISSUER_TRANSIENT: [
    rel(0.33, 'bank/gateway blips clear in minutes; catch the window'),
    rel(2, 'second pass once the acquirer has recovered'),
    clock(10, 8, 'final pass next business morning'),
  ],
  CUSTOMER_FIXABLE_FUNDS: [
    clock(10, 8, 'one cheap attempt next morning in case funds arrived'),
    refresh(1, 'align to the next likely balance refresh (payday)'),
    refresh(2, 'one attempt after the following refresh, then stop'),
  ],
  CUSTOMER_FIXABLE: [
    rel(1.5, 'auth failures are often a mistyped OTP; retry soon'),
    clock(10, 8, 'next morning, when the customer is available'),
    clock(10, 60, 'final attempt on day three before giving up'),
  ],
  METHOD_MISMATCH: [rel(0.1, 'no point waiting: the method cannot work, switch rails')],
  MANDATE_LIMIT: [
    clock(10, 8, 'mandate needs human re-authorisation; ask in the morning'),
    clock(10, 90, 'single reminder four days later, then stop'),
  ],
  HARD_DECLINE: [],
};
const FIXED_T3 = [rel(24, 'T+1 fixed'), rel(48, 'T+2 fixed'), rel(72, 'T+3 fixed')];

export function scheduleKey(cause, reason = '') {
  const text = reason.toLowerCase();
  const funds = text.includes('insufficient') || text.includes('low balance');
  return cause === 'CUSTOMER_FIXABLE' && funds ? 'CUSTOMER_FIXABLE_FUNDS' : cause;
}

function deferPastQuiet(ms) {
  if (!isQuiet(hourOf(ms))) return ms;
  const morning = atHour(ms, QUIET_TO);
  return morning <= ms ? morning + DAY : morning;
}

export function schedule(cause, failed, {adaptive = true, customerVisible = false, reason = ''} = {}) {
  const plan = adaptive ? ADAPTIVE[scheduleKey(cause, reason)] ?? [] : FIXED_T3;
  return plan.map(({at, why}) => {
    const when = at(failed);
    return {at: customerVisible ? deferPastQuiet(when) : when, why};
  });
}

const DECAY_HOURS = {ISSUER_TRANSIENT: 8, CUSTOMER_FIXABLE: 48, METHOD_MISMATCH: 240, MANDATE_LIMIT: 120};

function hoursSinceRefresh(when) {
  const date = new Date(when);
  const [day, hour] = [date.getUTCDate(), date.getUTCHours()];
  if (SALARY_DAYS.includes(day)) return hour;
  for (let back = 1; back < 8; back += 1) if (SALARY_DAYS.includes(day - back)) return back * 24 + hour;
  return null;
}

/** Chance that a plan brings the payment back, as outcomes.py works it out. `effect` is one perfectly timed attempt. */
export const planChance = (plan, effect, cause, failed, reason) =>
  1 - plan.reduce((miss, step, i) => miss * (1 - effect * 0.72 ** i * timingMultiplier(cause, step.at, failed, reason)), 1);

/** The simulator's assumption: how much of an action's effect is left at a given time. */
export function timingMultiplier(cause, when, failed, reason = '') {
  const hours = Math.max(0, (when - failed) / HOUR);
  if (scheduleKey(cause, reason) === 'CUSTOMER_FIXABLE_FUNDS') {
    const since = hoursSinceRefresh(when);
    return since !== null && since <= 48 ? 1 : 0.15 * Math.exp(-hours / 336);
  }
  return Math.exp(-hours / (DECAY_HOURS[cause] ?? 72));
}
