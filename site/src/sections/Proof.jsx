import {Text} from '@astryxdesign/core/Text';
import {n, points} from '../words.js';
import {Section, Waiting} from './Shared.jsx';

const NAMES = {
  'response (naive)': 'Predict who will pay', 'S-learner (naive)': 'One model, contact added as a column',
  'S-learner (+interact)': 'One model, contact affects every factor', 'T-learner': 'Two models, with and without contact (used here)',
  'X-learner': 'Two models, then model the difference',
};
const TOP = 0.5;

export default function Proof({results, ...loading}) {
  const groups = results?.deciles;
  return (
    <Section id="proof" tone="ink" title="Does it know who can be persuaded?"
      lede="Rank all 2,000 payments by how much the model thinks a nudge would help, cut them into ten groups, then compare handled and left-alone payments in each. The model learned from 20,000 other payments made by the same simulator.">
      {!results ? <Waiting what="The results" {...loading} /> : <>
        <div className="deciles-scroll" tabIndex={0} role="region" aria-label="Predicted and measured lift by group">
          <table className="deciles">
            <thead><tr><th scope="col">Group</th>{groups.map(g => <th key={g.decile} scope="col">{g.decile === 1 ? '1, most' : g.decile === 10 ? '10, least' : g.decile}</th>)}</tr></thead>
            <tbody>
              <tr className="bars" aria-hidden="true"><td />{groups.map(g => (
                <td key={g.decile}><div><i className="predicted" style={{height: `${(g.mean_score / TOP) * 100}%`}} /><i className="measured" style={{height: `${(Math.max(0, g.observed_uplift) / TOP) * 100}%`}} /></div></td>))}</tr>
              <tr><th scope="row"><span className="key predicted" /> Predicted</th>{groups.map(g => <td key={g.decile}>{points(g.mean_score).replace(' pts', '')}</td>)}</tr>
              <tr><th scope="row"><span className="key measured" /> Measured</th>{groups.map(g => <td key={g.decile}>{points(g.observed_uplift).replace(' pts', '')}</td>)}</tr>
            </tbody>
          </table>
        </div>
        <p className="proof-note">
          In points of recovery rate. The two ends are far apart, as they should be: {points(groups[0].mean_score)} predicted and {points(groups[0].observed_uplift)} measured
          at the top, {points(groups[9].mean_score)} and {points(groups[9].observed_uplift)} at the bottom. The middle is noisy, because
          each group has only {Math.min(...groups.map(g => g.n_control))} to {Math.max(...groups.map(g => g.n_control))} payments left alone.
        </p>

        <div className="trial">
          <div>
            <h3 className="subtitle">The usual approach finds the wrong people</h3>
            <Text as="p">
              A separate simulated trial of {n(results.rct.n_total)} people, where each person&rsquo;s true response to contact is known. It was built so that likely payers and persuadable people are different groups.
              A score of 1 would rank them perfectly by how much contact helps.
            </Text>
          </div>
          <dl>
            {results.rct.models.filter(m => m.corr != null).map(m => (
              <div key={m.label} className={m.label === 'T-learner' ? 'ours' : ''}>
                <dt>{NAMES[m.label]}</dt><dd><i style={{width: `calc((100% - 3.5em) * ${m.corr})`}} aria-hidden="true" /><b>{m.corr.toFixed(2)}</b></dd>
              </div>))}
          </dl>
        </div>
        <p className="proof-note">
          Contacting the top tenth picked by the model used here lifted payments by {(results.rct.models.find(m => m.label === 'T-learner').u10 * 100).toFixed(1)} points.
          The tenth most likely to pay gave {(results.rct.models[0].u10 * 100).toFixed(1)}.
        </p>
      </>}
    </Section>
  );
}
