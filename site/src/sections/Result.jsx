import {useMemo, useState} from 'react';
import {Button} from '@astryxdesign/core/Button';
import {Text} from '@astryxdesign/core/Text';
import {rerun, trueValue} from '../engine/experiment.js';
import {n, pct, plural, rupees} from '../words.js';
import {Section, Waiting} from './Shared.jsx';

const [LOW, HIGH, BIN] = [-200000, 700000, 15000];
const BINS = (HIGH - LOW) / BIN;
const x = value => Math.min(100, Math.max(0, ((value - LOW) / (HIGH - LOW)) * 100));
const LIMIT = 1000;
const mean = values => values.reduce((sum, v) => sum + v, 0) / values.length;

function Strip({name, tone, values, truth, recorded, tallest}) {
  const bins = useMemo(() => {
    const counts = Array(BINS).fill(0);
    for (const v of values) counts[Math.min(BINS - 1, Math.max(0, Math.floor((v - LOW) / BIN)))] += 1;
    return counts;
  }, [values]);
  return (
    <div className={`strip ${tone}`}>
      <p className="strip-name"><b>{name}</b> <span>{values.length ? `average ${rupees(mean(values))}` : `recorded ${rupees(recorded)}`}</span></p>
      <div className="strip-plot" role="img"
        aria-label={`${name}: recorded run ${rupees(recorded)}, true value ${rupees(truth)}${values.length ? `, average of ${plural(values.length, 'rerun')} ${rupees(mean(values))}` : ''}`}>
        {bins.map((count, i) => count > 0 && <i key={i} style={{left: `${(i / BINS) * 100}%`, width: `${100 / BINS}%`, height: `${(count / tallest) * 100}%`}} />)}
        <span className="truth" style={{left: `${x(truth)}%`}} />
        <span className="recorded" style={{left: `${x(recorded)}%`}} />
      </div>
    </div>
  );
}

function Rerun({payments, results}) {
  const [runs, setRuns] = useState({pa: [], pf: []});
  const truth = useMemo(() => ({pa: trueValue(payments, 'pa'), pf: trueValue(payments, 'pf')}), [payments]);
  const count = runs.pa.length;
  const add = times => setRuns(old => {
    const next = {pa: [...old.pa], pf: [...old.pf]};
    for (let i = 0; i < times && next.pa.length < LIMIT; i += 1) {
      next.pa.push(rerun(payments, 'pa', Math.random));
      next.pf.push(rerun(payments, 'pf', Math.random));
    }
    return next;
  });
  const wins = runs.pa.filter((v, i) => v > runs.pf[i]).length;
  const tallest = Math.max(4, ...['pa', 'pf'].map(k => {
    const counts = {};
    let top = 0;
    for (const v of runs[k]) { const b = Math.floor((v - LOW) / BIN); top = Math.max(top, counts[b] = (counts[b] ?? 0) + 1); }
    return top;
  }));
  return (
    <div className="rerun">
      <div className="rerun-head">
        <div>
          <h3 className="subtitle">Was it luck? Run it again.</h3>
          <Text as="p">
            Each rerun rolls the dice afresh for all 2,000 payments, once with the agent&rsquo;s timing and once with a fixed retry
            on days 1, 2 and 3, the schedule Razorpay documents for subscriptions.
          </Text>
        </div>
        <div className="rerun-buttons">
          <Button label="Rerun once" variant="primary" onClick={() => add(1)} isDisabled={count >= LIMIT} />
          <Button label="Rerun 100 times" onClick={() => add(100)} isDisabled={count >= LIMIT} />
          {count > 0 && <Button label="Clear" variant="ghost" onClick={() => setRuns({pa: [], pf: []})} />}
        </div>
      </div>
      <Strip name="Timed by cause" tone="caused" values={runs.pa} truth={truth.pa} recorded={results.adaptive.incremental_rupees} tallest={tallest} />
      <Strip name="Fixed, days 1, 2 and 3" tone="fixed" values={runs.pf} truth={truth.pf} recorded={results.fixed.incremental_rupees} tallest={tallest} />
      <div className="axis" aria-hidden="true">{[-200000, 0, 200000, 400000, 600000].map(v => <span key={v} style={{left: `${x(v)}%`}}>{v === 0 ? '₹0' : `${v < 0 ? '−' : ''}₹${Math.abs(v) / 100000}L`}</span>)}</div>
      <p className="legend"><span className="key-recorded" /> Recorded run <span className="key-truth" /> True value, luck removed</p>
      <p role="status" className="rerun-verdict">
        {count === 0 ? <>The recorded runs gave {rupees(results.adaptive.incremental_rupees)} and {rupees(results.fixed.incremental_rupees)}. The true values, which only a simulation can know, are {rupees(truth.pa)} and {rupees(truth.pf)}.</>
          : <>Timing by cause came out ahead in <b>{n(wins)} of {plural(count, 'rerun')}</b>.{count >= LIMIT && ' That is the limit. Clear to start over.'}
            {count >= 100 && ' The averages sit a little below the true values because the 418 payments left alone happened to be slightly likelier to pay by themselves.'}</>}
      </p>
    </div>
  );
}

export default function Result({results, batch, ...loading}) {
  const a = results?.adaptive;
  return (
    <Section id="result" title="It collected ₹5.97 lakh. It caused half of that."
      lede="Before scoring anything, one payment in five was set aside at random and left alone. What those customers paid anyway is the baseline, and only the money above it counts.">
      {!a || !batch ? <Waiting what="The results" {...loading} /> : <>
        <div className="split" role="img" aria-label={`${rupees(a.gross_recovered_rupees)} collected: ${rupees(a.counterfactual_rupees)} would have come back anyway, ${rupees(a.incremental_rupees)} was caused by the agent`}>
          <div className="anyway" style={{flexGrow: a.counterfactual_rupees}}><b>{rupees(a.counterfactual_rupees)}</b><span>would have come back anyway</span></div>
          <div className="caused" style={{flexGrow: a.incremental_rupees}}><b>{rupees(a.incremental_rupees)}</b><span>caused by the agent</span></div>
        </div>
        <dl className="facts">
          <div><dt>Left alone</dt><dd>{pct(a.control_recovery_rate)}</dd><p>of {n(a.n_control)} payments came back</p></div>
          <div><dt>Handled by the agent</dt><dd>{pct(a.treated_recovery_rate)}</dd><p>of {n(a.n_treated)} payments came back</p></div>
          <div><dt>95% range</dt><dd>{rupees(a.incremental_ci_rupees[0])} to {rupees(a.incremental_ci_rupees[1])}</dd><p>wide, because a few large payments dominate</p></div>
          <div><dt>Messages sent</dt><dd>{n(a.contacts_sent)}</dd><p>against {n(results.fixed.contacts_sent)} on the fixed schedule</p></div>
        </dl>
        <Rerun payments={batch.payments} results={results} />
      </>}
    </Section>
  );
}
