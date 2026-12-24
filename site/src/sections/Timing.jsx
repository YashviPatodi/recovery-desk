import {useState} from 'react';
import {DateInput} from '@astryxdesign/core/DateInput';
import {Slider} from '@astryxdesign/core/Slider';
import {formatTime, hourOf, parseTime, schedule, timingMultiplier} from '../engine/timing.js';
import {hourLabel, pct, when, why} from '../words.js';
import {Section} from './Shared.jsx';

const CASES = [
  {label: 'Bank was down', cause: 'ISSUER_TRANSIENT', reason: '', message: false, note: 'Banks recover in minutes. A day later the customer has often bought elsewhere.'},
  {label: 'No money yet', cause: 'CUSTOMER_FIXABLE', reason: 'insufficient funds', message: true, note: 'Nothing changes until money arrives, so the plan waits for payday.'},
  {label: 'Wrong OTP', cause: 'CUSTOMER_FIXABLE', reason: 'otp', message: true, note: 'Intent fades over a couple of days, so the first message goes out quickly.'},
  {label: 'Autopay lapsed', cause: 'MANDATE_LIMIT', reason: 'mandate', message: true, note: 'Only the customer can renew it, so ask twice and stop.'},
  {label: 'Card stolen', cause: 'HARD_DECLINE', reason: 'stolen', message: false, note: 'No attempt can work, so none is made.'},
];
const TICKS = [[1, '1 hour'], [6, '6 hours'], [24, '1 day'], [72, '3 days'], [168, '1 week'], [720, '1 month']];
const END = 800;
const x = hours => (Math.log1p(hours * 2) / Math.log1p(END * 2)) * 100;

function Lane({name, plan, failed, item, tone}) {
  return (
    <div className={`lane ${tone}`}>
      <h3>{name}</h3>
      <div className="lane-track" aria-hidden="true">
        {plan.map(step => {
          const left = timingMultiplier(item.cause, step.at, failed, item.reason);
          const size = 14 + 34 * Math.sqrt(left);
          return <span key={step.at} style={{left: `${x((step.at - failed) / 3.6e6)}%`, width: size, height: size}} />;
        })}
        {plan.length === 0 && <em>No attempts</em>}
      </div>
      {plan.length > 0 && (
        <ol className="lane-list">
          {plan.map(step => (
            <li key={step.at}><b>{when(step.at)}</b><span>{why(step.why).replace(/^T\+(\d) fixed$/, 'Day $1, whatever the cause')}</span>
              <em>{pct(timingMultiplier(item.cause, step.at, failed, item.reason), 0)} of the effect left</em></li>
          ))}
        </ol>
      )}
    </div>
  );
}

export default function Timing() {
  const [index, setIndex] = useState(0);
  const [failed, setFailed] = useState(parseTime('2026-08-20T21:30'));
  const item = CASES[index];
  const options = {customerVisible: item.message, reason: item.reason};
  const dead = item.cause === 'HARD_DECLINE';
  return (
    <Section id="timing" tone="pale" title="When to retry depends on why it failed"
      lede="A fixed schedule treats a bank outage and an empty account the same way. Pick a cause and compare.">
      <div className="timing-controls">
        <div className="chips" role="group" aria-label="Why it failed">
          {CASES.map((c, i) => <button key={c.label} type="button" aria-pressed={i === index} onClick={() => setIndex(i)}>{c.label}</button>)}
        </div>
        <DateInput label="Failed on" value={formatTime(failed).slice(0, 10)} onChange={d => d && setFailed(parseTime(d + formatTime(failed).slice(10)))} />
        <Slider label="At" min={0} max={23} value={hourOf(failed)} valueDisplay="text" formatValue={h => hourLabel(h).replace('00', '30').replace(/^30:00/, '00:30')} onChange={h => setFailed(new Date(failed).setUTCHours(h))} />
      </div>
      <p className="timing-note" role="status">{item.note}</p>
      <div className="lanes">
        <Lane name="Timed by cause" tone="caused" item={item} failed={failed} plan={schedule(item.cause, failed, options)} />
        <Lane name="Fixed, days 1, 2 and 3" tone="fixed" item={item} failed={failed} plan={schedule(item.cause, failed, {...options, adaptive: false})} />
        <div className="lane-axis" aria-hidden="true">{TICKS.map(([h, label]) => <span key={h} style={{left: `${x(h)}%`}}>{label}</span>)}</div>
      </div>
      <p className="small">
        {dead ? 'The agent also stops chasing dead ends on a fixed schedule. This shows the schedule alone.'
          : 'Bigger dots mean more of the effect is left. How fast it fades is an assumption of the simulation, not a measurement.'}
        {item.message && ' Messages due between 22:00 and 08:00 wait until 08:00.'}
      </p>
    </Section>
  );
}
