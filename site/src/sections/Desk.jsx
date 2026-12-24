import {useEffect, useMemo, useRef, useState} from 'react';
import {Button} from '@astryxdesign/core/Button';
import {DateInput} from '@astryxdesign/core/DateInput';
import {NumberInput} from '@astryxdesign/core/NumberInput';
import {SegmentedControl, SegmentedControlItem} from '@astryxdesign/core/SegmentedControl';
import {Selector} from '@astryxdesign/core/Selector';
import {Slider} from '@astryxdesign/core/Slider';
import {Switch} from '@astryxdesign/core/Switch';
import {TextInput} from '@astryxdesign/core/TextInput';
import {classify} from '../engine/diagnose.js';
import {CONTACT_ACTIONS, NONE, WEEKLY_CAP, decide} from '../engine/decide.js';
import {formatTime, hourOf, onDate, parseTime} from '../engine/timing.js';
import {ACTION, BLOCK, CAUSE, GATE, hourLabel, mid, pct, plural, points, rupees, rupeesExact, when, why} from '../words.js';
import {Waiting} from './Shared.jsx';

const BANK_DOWN = 'Your payment could not be completed as the bank server was down';
const MESSAGES = [
  {value: BANK_DOWN, label: 'Bank server was down'},
  {value: 'Payment failed because of insufficient funds in the account', label: 'Insufficient funds'},
  {value: 'Payment failed due to incorrect OTP or authentication failure', label: 'Incorrect OTP'},
  {value: 'Payment was not completed on time. The UPI collect request expired', label: 'UPI request expired'},
  {value: 'International cards are not supported for this merchant', label: 'International card not supported'},
  {value: 'The mandate has expired and needs to be re-authorised', label: 'Autopay mandate expired'},
  {value: 'Card reported lost or stolen by the issuing bank', label: 'Card reported stolen'},
  {value: 'Transaction declined by bank', label: 'Declined, no reason given'},
];
const OWN = 'own';
const MAX = 80000;

export const START = {
  amount: 1500000, reason: BANK_DOWN, method: 'upi', tier: 'metro', subscription: false, attempt: 1,
  priorFailures: 0, priorSuccesses: 1, priorContacts: 0, optedOut: false, failedAt: parseTime('2026-08-20T14:04'),
};
const EXAMPLES = [
  {label: 'Bank blip, ₹15,000', set: {}},
  {label: 'Small order, ₹99', set: {amount: 9900, reason: MESSAGES[2].value, attempt: 3}},
  {label: 'No money yet', set: {amount: 240000, reason: MESSAGES[1].value}},
  {label: 'Opted out', set: {amount: 240000, reason: MESSAGES[2].value, attempt: 2, optedOut: true}},
  {label: 'Stolen card', set: {amount: 4000000, reason: MESSAGES[6].value, method: 'card'}},
];
// The amount slider is logarithmic: ₹50 to ₹80,000.
const toSlider = paise => Math.round(100 * Math.log(Math.max(50, paise / 100) / 50) / Math.log(MAX / 50));
const fromSlider = position => {
  const value = 50 * (MAX / 50) ** (position / 100);
  const step = 10 ** Math.max(0, Math.floor(Math.log10(value)) - 1);
  return Math.min(MAX, Math.round(value / step) * step) * 100;
};

function verdictReason({chosen, options, runnerUp, bestBlocked}, cause) {
  if (chosen.action !== NONE) {
    return runnerUp ? `Worth ${rupees((chosen.ev - runnerUp.ev) / 100)} more than the next best, ${mid(ACTION[runnerUp.action])}.`
      : 'Nothing else that is allowed pays for itself.';
  }
  if (cause === 'HARD_DECLINE') return 'The bank has refused for good. Any attempt would be money spent on nothing.';
  if (bestBlocked) return `${ACTION[bestBlocked.action]} would pay, but it is not allowed: ${BLOCK[bestBlocked.reason]}.`;
  const best = options.find(o => o.action !== NONE);
  return `The best option, ${mid(ACTION[best.action])}, would lose ${rupeesExact(-best.ev / 100)}.`;
}

function Slip({payment, reading, result}) {
  const {chosen, alone} = result;
  const acts = chosen.action !== NONE;
  const amount = payment.amount / 100;
  const contact = CONTACT_ACTIONS.has(chosen.action);
  return (
    <div className="slip-paper">
      <p className="slip-top"><span>Failed {when(payment.failedAt)}</span><b>{rupeesExact(amount)}</b></p>
      <p className="slip-label">The agent would</p>
      <h2 className={`verdict ${acts ? '' : 'idle'}`} aria-live="polite">{ACTION[chosen.action]}</h2>
      <p className="slip-reason">{verdictReason(result, reading.cause)}</p>
      <dl className="slip-lines">
        <div><dt>Pays without help</dt><dd>{pct(alone)}</dd></div>
        {acts && <>
          <div><dt>Odds moved by this</dt><dd>{points(chosen.tau)}</dd></div>
          <div className="rule"><dt>{pct(chosen.tau)} of {Number.isInteger(amount) ? rupees(amount) : rupeesExact(amount)}</dt><dd>{rupeesExact(chosen.tau * amount)}</dd></div>
          <div><dt>{plural(chosen.attempts, contact ? 'message' : 'attempt')}</dt><dd>{rupeesExact(-chosen.send / 100)}</dd></div>
          {contact && <div><dt>Goodwill, ₹12 a message</dt><dd>{rupeesExact(-chosen.goodwill / 100)}</dd></div>}
        </>}
        <div className="total"><dt>Worth</dt><dd>{rupeesExact(chosen.ev / 100)}</dd></div>
      </dl>
      {result.breakEven > 1 && <p className="slip-note">Stops paying for itself at about {rupees(result.breakEven)}.</p>}
      {contact && payment.priorContacts + chosen.attempts > WEEKLY_CAP && (
        <p className="slip-note">Priced for {chosen.attempts}, but only {WEEKLY_CAP - payment.priorContacts} can go before the weekly limit stops it.</p>
      )}
      {chosen.plan.some((step, i) => i && step.at === chosen.plan[i - 1].at) && (
        <p className="slip-note">Two of these go out together, because both waited for the quiet hours to end.</p>
      )}
      {chosen.plan.length > 0 && (
        <ol className="slip-plan" aria-label="When it would act">
          {chosen.plan.map(step => <li key={step.at + step.why}><b>{when(step.at)}</b> {why(step.why)}</li>)}
        </ol>
      )}
    </div>
  );
}

/** On a phone the slip scrolls away while the controls are in use, so keep the verdict in reach. */
function PhoneVerdict({slip, result}) {
  const [show, setShow] = useState(false);
  useEffect(() => {
    const update = () => {
      const paper = slip.current?.getBoundingClientRect();
      const desk = document.getElementById('desk')?.getBoundingClientRect();
      setShow(Boolean(paper && desk) && (paper.top + 190 < 56 || paper.top + 190 > window.innerHeight) && desk.bottom > window.innerHeight * 0.6);
    };
    update();
    window.addEventListener('scroll', update, {passive: true});
    window.addEventListener('resize', update);
    return () => { window.removeEventListener('scroll', update); window.removeEventListener('resize', update); };
  }, [slip]);
  if (!show) return null;
  return (
    <button type="button" className="phone-verdict" onClick={() => { slip.current.focus({preventScroll: true}); slip.current.scrollIntoView({block: 'start'}); }}>
      <b>{ACTION[result.chosen.action]}</b><span>{rupeesExact(result.chosen.ev / 100)}</span>
    </button>
  );
}

function Options({result}) {
  const top = Math.max(1, ...result.options.map(o => Math.abs(o.ev)));
  return (
    <ul className="options">
      {result.options.map(o => {
        const failedGate = o.checks.find(([, passed]) => !passed);
        return (
          <li key={o.action} className={`${o === result.chosen ? 'chosen' : ''} ${o.allowed ? '' : 'barred'}`}>
            <span className="option-name">{ACTION[o.action]}{o === result.chosen && <em>Chosen</em>}{!o.allowed && <em>Not allowed</em>}</span>
            <span className="option-bar" aria-hidden="true"><i className={o.ev < 0 ? 'loss' : ''} style={{width: `${(Math.abs(o.ev) / top) * 100}%`}} /></span>
            <span className="option-ev">{rupeesExact(o.ev / 100)}</span>
            <span className="option-note">
              {o.action === NONE ? 'No cost, no change' : failedGate ? `Stopped: ${mid(GATE[failedGate[0]][1])}`
                : `${points(o.tau)}, costs ${rupeesExact(o.cost / 100)}${o.trust < 0.5 ? `. Tried only ${plural(o.tried, 'time')}, so the estimate is cut to ${pct(o.trust, 0)}` : ''}`}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

export default function Desk({model, payment, onChange, failed, onRetry}) {
  // Several slider positions round to the same amount, so remember the one in use or arrow keys get stuck.
  const [position, setPosition] = useState(0);
  const slip = useRef(null);
  const set = patch => onChange({...payment, ...patch});
  const reading = useMemo(() => classify(payment.reason), [payment.reason]);
  const result = useMemo(() => model && decide(model, {...payment, cause: reading.cause}), [model, payment, reading]);
  const known = MESSAGES.some(m => m.value === payment.reason);
  const own = payment.typing || !known;
  const gates = result && (result.chosen.action === NONE ? result.bestBlocked : result.chosen);

  return (
    <section id="desk" className="hero" aria-labelledby="desk-title">
      <div className="wrap hero-grid">
        <div className="hero-copy">
          <h1 id="desk-title" className="headline">Some failed payments aren&rsquo;t worth chasing.</h1>
          <p className="hero-lede">
            Some come back on their own, and some never will. This agent works out how much a nudge would change the odds,
            and acts only when that is worth more than it costs. Price one yourself.
          </p>
          <div className="examples" role="group" aria-label="Examples">
            {EXAMPLES.map(e => <button key={e.label} type="button" onClick={() => onChange({...START, ...e.set})}>{e.label}</button>)}
          </div>
        </div>

        <form className="controls" aria-label="The failed payment" onSubmit={event => event.preventDefault()}>
          <div className="amount">
            <NumberInput label="Amount" startIcon={<span className="rupee">₹</span>} min={1} max={MAX} value={payment.amount / 100} isWheelEnabled={false}
              formatValue={value => value.toLocaleString('en-IN')} onChange={value => value != null && set({amount: Math.round(value * 100)})} />
            <Slider label="Amount slider" isLabelHidden min={0} max={100} value={fromSlider(position) === payment.amount ? position : toSlider(payment.amount)} valueDisplay="none"
              formatValue={position => rupees(fromSlider(position) / 100)} onChange={p => { setPosition(p); set({amount: fromSlider(p)}); }} />
          </div>
          <div className="reason">
            <Selector label="What the bank said" value={own ? OWN : payment.reason}
              options={[...MESSAGES, {type: 'divider'}, {value: OWN, label: 'Type a message…'}]}
              onChange={value => set(value === OWN ? {typing: true} : {typing: false, reason: value})} />
            {own && <TextInput label="Bank message" value={payment.reason} onChange={value => set({reason: value})} />}
            <p className="reading">
              Read as <b>{CAUSE[reading.cause].toLowerCase()}</b>
              {reading.matched ? <>, from &ldquo;{reading.matched.toLowerCase()}&rdquo;</> : ', the default when no rule matches'}
            </p>
          </div>
          <div className="pair">
            <Slider label="Hour it failed" min={0} max={23} value={hourOf(payment.failedAt)} valueDisplay="text" formatValue={hourLabel}
              onChange={hour => set({failedAt: new Date(payment.failedAt).setUTCHours(hour)})} />
            <div className="attempts">
              <span aria-hidden="true">Attempts so far</span>
            <SegmentedControl label="Attempts so far" value={String(payment.attempt)} onChange={v => set({attempt: Number(v)})}>
              {['1', '2', '3', '4'].map(v => <SegmentedControlItem key={v} value={v} label={v} />)}
            </SegmentedControl>
            </div>
          </div>
          <div className="switches">
            <Switch label="Subscription payment" value={payment.subscription} onChange={v => set({subscription: v})} />
            <Switch label="Customer opted out of messages" value={payment.optedOut} onChange={v => set({optedOut: v})} />
          </div>
          <details className="more">
            <summary>More about the customer</summary>
            <div className="more-grid">
              <Selector label="Paid by" value={payment.method} onChange={v => set({method: v})}
                options={[{value: 'upi', label: 'UPI'}, {value: 'card', label: 'Card'}, {value: 'netbanking', label: 'Netbanking'}, {value: 'wallet', label: 'Wallet'}]} />
              <Selector label="City" value={payment.tier} onChange={v => set({tier: v})}
                options={[{value: 'metro', label: 'Metro'}, {value: 'tier2', label: 'Tier 2'}, {value: 'tier3', label: 'Tier 3'}]} />
              <NumberInput label="Earlier failures" min={0} max={10} isIntegerOnly value={payment.priorFailures} isWheelEnabled={false} onChange={v => v != null && set({priorFailures: v})} />
              <NumberInput label="Earlier successes" min={0} max={20} isIntegerOnly value={payment.priorSuccesses} isWheelEnabled={false} onChange={v => v != null && set({priorSuccesses: v})} />
              <NumberInput label="Messages this week" min={0} max={7} isIntegerOnly value={payment.priorContacts} isWheelEnabled={false} onChange={v => v != null && set({priorContacts: v})} />
              <DateInput label="Date it failed" width="100%" value={formatTime(payment.failedAt).slice(0, 10)}
                min="2000-01-01" max="2099-12-31" onChange={date => date && set({failedAt: onDate(payment.failedAt, date)})} />
            </div>
          </details>
        </form>

        <div className="slip" id="slip" ref={slip} role="region" tabIndex={-1} aria-label="Decision">
          {result ? <Slip payment={payment} reading={reading} result={result} />
            : <div className="slip-paper"><Waiting what="The model" failed={failed} onRetry={onRetry} /></div>}
        </div>
      </div>

      {result && <PhoneVerdict slip={slip} result={result} />}
      {result && (
        <div className="wrap priced">
          <div>
            <h2 className="subtitle">Every option, priced</h2>
            <Options result={result} />
          </div>
          <div>
            <h2 className="subtitle">Checks before sending</h2>
            {gates ? (
              <ul className="gates">
                {gates.checks.filter(([gate]) => GATE[gate]).map(([gate, passed]) => (
                  <li key={gate} className={passed ? '' : 'failed'}><b>{passed ? 'Pass' : 'Stop'}</b>{' '}
                    {gate === 'opt_out' && passed && payment.optedOut ? 'Opted out, but this sends no message' : GATE[gate][passed ? 0 : 1]}</li>))}
              </ul>
            ) : <p>Nothing is being sent, so there is nothing to check.</p>}
          </div>
        </div>
      )}
    </section>
  );
}
