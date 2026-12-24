import {useMemo, useRef, useState} from 'react';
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

function Rerun({payments, results, truth}) {
  const [runs, setRuns] = useState({pa: [], pf: []});
  const first = useRef(null);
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
            on days 1, 2 and 3, the schedule Razorpay documents for subscriptions. The model was retrained for each, so the actions differ as well as the timing.
          </Text>
        </div>
        <div className="rerun-buttons" ref={first}>
          <Button label="Rerun once" variant="primary" onClick={() => add(1)} isDisabled={count >= LIMIT} />
          <Button label="Rerun 100 times" onClick={() => add(100)} isDisabled={count >= LIMIT} />
          {count > 0 && <Button label="Clear" variant="ghost" onClick={() => { setRuns({pa: [], pf: []}); first.current?.querySelector('button')?.focus(); }} />}
        </div>
      </div>
      <Strip name="Timed by cause" tone="caused" values={runs.pa} truth={truth.pa} recorded={results.adaptive.incremental_rupees} tallest={tallest} />
      <Strip name="Fixed, days 1, 2 and 3" tone="fixed" values={runs.pf} truth={truth.pf} recorded={results.fixed.incremental_rupees} tallest={tallest} />
      <div className="axis" aria-hidden="true">{[-200000, 0, 200000, 400000, 600000].map(v => <span key={v} style={{left: `${x(v)}%`}}>{v === 0 ? '₹0' : `${v < 0 ? '−' : ''}₹${Math.abs(v) / 100000}L`}</span>)}</div>
      <p className="legend"><span className="key-recorded" /> Recorded run <span className="key-truth" /> True value, luck removed</p>
      <p role="status" className="rerun-verdict">
        {count === 0 ? <>The recorded runs gave {rupees(results.adaptive.incremental_rupees)} and {rupees(results.fixed.incremental_rupees)}. The true values, which only a simulation can know, are {rupees(truth.pa)} and {rupees(truth.pf)}, so both runs came out high.</>
          : <>Timing by cause came out ahead in <b>{n(wins)} of {plural(count, 'rerun')}</b>.{count >= LIMIT && ' That is the limit. Clear to start over.'}
            {count >= 100 && ' The averages sit a little below the true values because the lottery left alone 418 payments with slightly better odds than the rest.'}</>}
      </p>
    </div>
  );
}

export default function Result({results, batch, ...loading}) {
  const truth = useMemo(() => batch && {pa: trueValue(batch.payments, 'pa'), pf: trueValue(batch.payments, 'pf')}, [batch]);
  const a = results?.adaptive;
  return (
    <Section id="result" title="It collected ₹5.83 lakh. Not all of that counts."
      lede="Before any of the 2,000 simulated payments was scored, about one in five was picked at random and left alone. What those customers paid anyway is the baseline, and the agent takes credit only for the money above it.">
      {!a || !batch ? <Waiting what="The results" {...loading} /> : <>
        <div className="split" role="img" aria-label={`${rupees(a.gross_recovered_rupees)} collected: ${rupees(a.counterfactual_rupees)} expected anyway, ${rupees(a.incremental_rupees)} credited to the agent`}>
          <div className="anyway" style={{flexGrow: a.counterfactual_rupees}}><b>{rupees(a.counterfactual_rupees)}</b><span>expected anyway, judging by the group left alone</span></div>
          <div className="caused" style={{flexGrow: a.incremental_rupees}}><b>{rupees(a.incremental_rupees)}</b><span>credited to the agent</span></div>
        </div>
        <dl className="facts">
          <div><dt>Left alone</dt><dd>{pct(a.control_recovery_rate)}</dd><dd className="fact-note">of {n(a.n_control)} payments came back</dd></div>
          <div><dt>Handled by the agent</dt><dd>{pct(a.treated_recovery_rate)}</dd><dd className="fact-note">of {n(a.n_treated)} payments came back</dd></div>
          <div><dt>95% range</dt><dd>{rupees(a.incremental_ci_rupees[0])} to {rupees(a.incremental_ci_rupees[1])}</dd><dd className="fact-note">for the agent’s share. Wide, because the group left alone is small</dd></div>
          <div><dt>Messages sent</dt><dd>{n(a.contacts_sent)}</dd><dd className="fact-note">against {n(results.fixed.contacts_sent)} on the fixed schedule</dd></div>
        </dl>
        <p className="lucky"><b>This run was a lucky one.</b> The group left alone paid less often than its odds suggested, which flatters the agent. With luck removed, it is worth {rupees(truth.pa)}.</p>
        <Rerun payments={batch.payments} results={results} truth={truth} />
      </>}
    </Section>
  );
}
