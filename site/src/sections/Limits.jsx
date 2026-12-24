import {Link} from '@astryxdesign/core/Link';
import {REPO} from '../App.jsx';
import {n, pct} from '../words.js';
import {Section} from './Shared.jsx';

export default function Limits({results}) {
  const cap = results?.cap;
  return (
    <Section id="limits" title="What this does and doesn’t show">
      <dl className="limits">
        <div><dt>The payments are simulated</dt><dd>No public dataset of failed-payment recovery exists. How much each action helps, and how fast that fades, are assumptions written in the code. The rupee figures are not a forecast.</dd></div>
        <div><dt>The comparison is fair</dt><dd>Both schedules face the same payments, the same assumptions and the same random split. That is what makes the gap between them mean something.</dd></div>
        <div><dt>₹12 of goodwill is a judgement</dt><dd>It is the price put on bothering someone, and it decides when a small payment gets a silent retry instead of a message.</dd></div>
        {cap && <div><dt>The weekly limit has a gap</dt><dd>Three messages a week is enforced for each payment, not across a customer&rsquo;s other failed payments. In this run {n(cap.over)} of {n(cap.customers)} customers contacted got more than three in seven days.</dd></div>}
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
