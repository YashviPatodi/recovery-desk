import {useMemo, useRef, useState} from 'react';
import {Button} from '@astryxdesign/core/Button';
import {Pagination} from '@astryxdesign/core/Pagination';
import {Selector} from '@astryxdesign/core/Selector';
import {TextInput} from '@astryxdesign/core/TextInput';
import {CONTACT_ACTIONS} from '../engine/decide.js';
import {classify} from '../engine/diagnose.js';
import {parseTime} from '../engine/timing.js';
import {ACTION, BLOCK, CAUSE, mid, pct, plural, points, rupees, rupeesExact, when, why} from '../words.js';
import {Section, Waiting} from './Shared.jsx';

const PAGE = 10;
const METHOD = {upi: 'UPI', card: 'Card', netbanking: 'Netbanking', wallet: 'Wallet'};
const GROUPS = [{value: 'all', label: 'All payments'}, {value: 'treated', label: 'Handled by the agent'}, {value: 'control', label: 'Left alone, by lottery'}, {value: 'blocked', label: 'Stopped by a check'}];
const OUTCOMES = [{value: 'all', label: 'Any result'}, {value: 'acted', label: 'Paid after the agent acted'}, {value: 'own', label: 'Paid on their own'}, {value: 'unpaid', label: 'Not paid'}];

const outcome = p => (!p.recovered ? 'unpaid' : p.via ? 'acted' : 'own');
const outcomeLabel = p => ({unpaid: 'Not paid', acted: `Paid on try ${p.used}`, own: 'Paid on its own'})[outcome(p)];
const did = p => (p.arm === 'control' ? 'Left alone, by lottery' : ACTION[p.action]);

function Record({p, whys, onTry}) {
  const rule = classify(p.reason).matched;
  const options = [...p.alts].sort((a, b) => b[3] - a[3]);
  const best = options[0];
  const contact = CONTACT_ACTIONS.has(p.action);
  return (
    <div className="case">
      <p className="case-id">{p.id}</p>
      <h3>{rupeesExact(p.amount / 100)}, {outcomeLabel(p).toLowerCase()}</h3>
      <ol className="trail">
        <li><b>Failed</b> {when(p.failed)}, {METHOD[p.method]}{p.sub ? ' subscription' : ''}, attempt {p.try}. The bank said &ldquo;{p.reason}&rdquo;.</li>
        <li><b>Read as</b> {CAUSE[p.cause].toLowerCase()}{rule ? `, from “${rule.toLowerCase()}”` : ', because no rule matched'}.
          {p.trueCause !== p.cause && ` Wrong: it was really ${CAUSE[p.trueCause].toLowerCase()}.`}</li>
        {p.arm === 'control'
          ? <li><b>Left alone</b> The lottery put it in the comparison group, so nothing was sent.</li>
          : <>
            <li><b>Priced</b> {pct(p.p)} likely to pay without help. {best
              ? <>Best option: {mid(ACTION[best[0]])}, {points(best[1])}, worth {rupees(best[3] / 100)}.</> : 'Nothing can recover a dead end.'}</li>
            <li><b>Checked</b> {p.blocked ? `Stopped: ${BLOCK[p.blocked]}.` : p.action === 'NONE' ? 'Nothing to send, so nothing to check.' : 'All checks passed.'}</li>
            <li><b>Did</b> {p.action === 'NONE' ? 'Nothing.' : <>{ACTION[p.action]}, {p.sent} of {plural(p.plan.length, contact ? 'planned message' : 'planned attempt')} sent.
              {p.stopped && ` Stopped because ${BLOCK[p.stopped]}.`}</>}
              {p.sent > 0 && <ul>{p.plan.slice(0, p.sent).map(([at, w]) => <li key={at + w}>{when(at)}: {mid(why(whys[w]))}</li>)}</ul>}</li>
          </>}
        <li><b>Result</b> {outcome(p) === 'acted' ? `Paid after try ${p.used}.${p.plan.length > p.sent ? ' The rest of the plan was dropped.' : ''}` : outcome(p) === 'own' ? 'Paid without any help.' : 'Never paid.'}</li>
      </ol>
      {p.blocked && <p className="case-note">The recorded run stops when its best option is not allowed. The desk goes on to the best one that is.</p>}
      <Button label="Try it on the desk" onClick={() => onTry({
        amount: p.amount, reason: p.reason, method: p.method, tier: p.tier, subscription: p.sub === 1, attempt: p.try,
        priorFailures: p.prior[0], priorSuccesses: p.prior[1], priorContacts: 0, optedOut: p.optedOut === 1, failedAt: parseTime(p.failed),
      })} />
    </div>
  );
}

export default function Payments({batch, onTry, ...loading}) {
  const [query, setQuery] = useState('');
  const [group, setGroup] = useState('all');
  const [result, setResult] = useState('all');
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState('pay_b7000000');
  const panel = useRef(null);
  const change = setter => value => { setter(value); setPage(1); };

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (batch?.payments ?? []).filter(p =>
      (group === 'all' || (group === 'blocked' ? p.blocked : p.arm === group))
      && (result === 'all' || outcome(p) === result)
      && (!q || p.id.includes(q) || p.customer.includes(q) || p.reason.toLowerCase().includes(q)));
  }, [batch, query, group, result]);
  const shown = rows.slice((page - 1) * PAGE, page * PAGE);
  const current = batch?.payments.find(p => p.id === open);

  const show = id => {
    setOpen(id);
    requestAnimationFrame(() => {
      const box = panel.current?.getBoundingClientRect();
      if (box && (box.top > window.innerHeight * 0.6 || box.top < 0)) {
        panel.current.focus({preventScroll: true});
        panel.current.scrollIntoView({block: 'start'});
      }
    });
  };

  return (
    <Section id="payments" title="Open any of the 2,000 payments"
      lede="Every payment keeps a record of what the agent read, priced, checked, sent and got.">
      {!batch ? <Waiting what="The payments" {...loading} /> : (
        <div className="ledger">
          <div>
            <div className="filters">
              <TextInput label="Search" placeholder="Payment, customer or bank message" value={query} onChange={change(setQuery)} hasClear />
              <Selector label="Group" options={GROUPS} value={group} onChange={change(setGroup)} />
              <Selector label="Result" options={OUTCOMES} value={result} onChange={change(setResult)} />
            </div>
            <p className="count" role="status">{rows.length ? plural(rows.length, 'payment') : 'No payment matches. Try a shorter search or another filter.'}</p>
            <ul className="rows">
              {shown.map(p => (
                <li key={p.id}>
                  <button type="button" aria-pressed={p.id === open} onClick={() => show(p.id)}>
                    <b>{rupees(p.amount / 100)}</b><span className="row-did">{did(p)}<small>{CAUSE[p.cause]}</small></span>
                    <span className={`row-out ${outcome(p)}`}>{outcomeLabel(p)}</span>
                  </button>
                </li>
              ))}
            </ul>
            {rows.length > PAGE && <Pagination label="Payments" page={page} onChange={setPage} totalItems={rows.length} pageSize={PAGE} variant="count" />}
          </div>
          <div ref={panel} tabIndex={-1} className="case-holder" role="region" aria-label="Payment record">{current && <Record p={current} whys={batch.whys} onTry={onTry} />}</div>
        </div>
      )}
    </Section>
  );
}
