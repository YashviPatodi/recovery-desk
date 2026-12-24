import {formatTime} from './engine/timing.js';

const inr = digits => new Intl.NumberFormat('en-IN', {style: 'currency', currency: 'INR', minimumFractionDigits: digits, maximumFractionDigits: digits});
const [whole, exact] = [inr(0), inr(2)];
const minus = text => text.replace('-', '−');
export const rupees = value => minus(whole.format(Math.round(value) || 0));
export const rupeesExact = value => minus(exact.format(Math.abs(value) < 0.005 ? 0 : value));
export const n = value => value.toLocaleString('en-IN');
export const pct = (share, digits = 1) => `${(share * 100).toFixed(digits)}%`;
export const points = tau => `${tau < 0 ? '−' : '+'}${Math.abs(tau * 100).toFixed(1)} pts`;
export const plural = (count, word) => `${n(count)} ${word}${count === 1 ? '' : 's'}`;

const day = new Intl.DateTimeFormat('en-GB', {weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC'});
export const when = value => {
  const ms = typeof value === 'string' ? Date.parse(`${value}:00Z`) : value;
  return `${day.format(ms).replace(',', '')}, ${formatTime(ms).slice(11)}`;
};
export const hourLabel = hour => `${String(hour).padStart(2, '0')}:00`;

export const ACTION = {
  NONE: 'Leave it alone', RETRY_SAME_RAIL: 'Retry silently', SUGGEST_ALT_METHOD: 'Offer another method',
  LINK_WHATSAPP: 'Send a WhatsApp link', LINK_EMAIL: 'Send an email link', LINK_SMS: 'Send an SMS link',
  MANDATE_REAUTH: 'Ask to renew autopay', HUMAN_ESCALATE: 'Hand to a person',
};
export const CAUSE = {
  ISSUER_TRANSIENT: 'Bank or gateway blip', CUSTOMER_FIXABLE: 'Customer has to act', METHOD_MISMATCH: 'Method can’t work here',
  MANDATE_LIMIT: 'Autopay lapsed or capped', HARD_DECLINE: 'Dead end',
};
export const GATE = {
  opt_out: ['Customer hasn’t opted out', 'Customer opted out'], hard_decline_stop: ['Not a dead end', 'Dead end'],
  max_attempts: ['Payment tried 3 times or fewer', 'Payment already tried more than 3 times'],
  contact_frequency: ['Under 3 messages this week', 'Already 3 messages this week'],
  quiet_hours: ['Not between 22:00 and 08:00', 'Between 22:00 and 08:00'],
};
export const BLOCK = {
  opted_out: 'customer opted out', hard_decline: 'dead end', max_attempts: 'tried too many times', contact_cap: 'weekly message limit',
  quiet_hours: 'quiet hours', merchant_cap: 'merchant limit', channel_dead_letter: 'the message could not be delivered',
};
const WHY = {
  'bank/gateway blips clear in minutes; catch the window': 'Bank blips clear in minutes',
  'second pass once the acquirer has recovered': 'Second try once the bank is back',
  'final pass next business morning': 'Last try next morning',
  'one cheap attempt next morning in case funds arrived': 'In case money arrived overnight',
  'align to the next likely balance refresh (payday)': 'Next likely payday',
  'one attempt after the following refresh, then stop': 'The likely payday after that',
  'auth failures are often a mistyped OTP; retry soon': 'First try',
  'next morning, when the customer is available': 'Next morning',
  'final attempt on day three before giving up': 'Last try on day three',
  'no point waiting: the method cannot work, switch rails': 'No point waiting, switch method',
  'mandate needs human re-authorisation; ask in the morning': 'Ask in the morning',
  'single reminder four days later, then stop': 'One reminder, then stop',
  'in-session switch: only possible before the customer leaves the page': 'While they’re still on the page',
};
/** Lower-case the first letter only, so WhatsApp and OTP survive mid-sentence. */
export const mid = text => text.charAt(0).toLowerCase() + text.slice(1);
export const why = text => WHY[text] ?? text.charAt(0).toUpperCase() + text.slice(1);
