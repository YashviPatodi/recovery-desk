import {Link} from '@astryxdesign/core/Link';
import {REPO} from '../App.jsx';
import {n, pct} from '../words.js';
import {Section} from './Shared.jsx';

export default function Limits({results}) {
  const run = results?.caveats;
  const cap = results?.cap;
  return (
    <Section id="limits" title="What this does and doesn’t show">
      <dl className="limits">
        <div><dt>The payments are simulated</dt><dd>I found no public dataset of failed-payment recovery. How much each action helps, and how fast that fades, are assumptions written in the code. The rupee figures are not a forecast.</dd></div>
        <div><dt>Some of the win is built in</dt><dd>The agent&rsquo;s schedule and the simulation share the same ideas: likely paydays, and bank blips that clear fast. If those are wrong in real life, the gap over a fixed schedule shrinks.</dd></div>
        {run && <div><dt>Silent retries are optimistic</dt><dd>The agent retries some one-off UPI and card payments in the background. In practice those usually need the customer to approve again. One-off payments were {n(run.silent.oneOff)} of the {n(run.silent.all)} silent retries.</dd></div>}
        {cap && <div><dt>It can message people too often</dt><dd>Three messages a week is enforced for each payment, not across a customer&rsquo;s other failed payments. {n(cap.over)} of {n(cap.customers)} customers contacted got more than three in seven days.</dd></div>}
        {run && <div><dt>Messages don&rsquo;t stop at payment</dt><dd>The run sends the whole plan, then works out the result. {n(run.late.afterPaying)} messages went out after the try that worked, and {n(run.late.toSelfPayers)} to people who paid by themselves.</dd></div>}
        <div><dt>₹12 of goodwill is a judgement</dt><dd>It is the price put on bothering someone, and it decides when a small payment gets a silent retry instead of a message.</dd></div>
        {results && <div><dt>It misreads one failure in five</dt><dd>Fixed rules read the bank&rsquo;s message and get {pct(results.adaptive.cause_accuracy_batch, 0)} right. Vague messages such as &ldquo;declined by bank&rdquo; are treated as a bank blip.</dd></div>}
        <div><dt>Nothing here sends anything</dt><dd>This page runs the decision engine in your browser, tested against the Python before each release. The repository can create real payment links, in Razorpay&rsquo;s test mode only. WhatsApp, SMS and email sending is simulated.</dd></div>
      </dl>
      <p className="limits-links">
        <Link href={`${REPO}/blob/main/RESULTS.md`} isExternalLink hasUnderline>Full output of every run</Link>
        <Link href={`${REPO}/blob/main/ARCHITECTURE.md`} isExternalLink hasUnderline>How it is built</Link>
      </p>
    </Section>
  );
}

export const Footer = () => (
  <footer className="footer"><div className="wrap">
    Built by <Link href="https://github.com/YashviPatodi" isExternalLink hasUnderline>Yashvi Patodi</Link> for the Razorpay AI Buildathon. An independent project, not a Razorpay product.
  </div></footer>
);
