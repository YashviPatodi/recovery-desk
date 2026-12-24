import {useCallback, useEffect, useState} from 'react';
import {AppShell} from '@astryxdesign/core/AppShell';
import {Button} from '@astryxdesign/core/Button';
import {TopNav, TopNavHeading, TopNavItem} from '@astryxdesign/core/TopNav';
import Desk, {START} from './sections/Desk.jsx';
import Result from './sections/Result.jsx';
import Timing from './sections/Timing.jsx';
import Payments from './sections/Payments.jsx';
import Proof from './sections/Proof.jsx';
import Limits, {Footer} from './sections/Limits.jsx';

export const REPO = 'https://github.com/YashviPatodi/recovery-desk';
const base = import.meta.env.BASE_URL;
const load = async name => {
  const response = await fetch(`${base}data/${name}`);
  if (!response.ok) throw new Error(`${name}: ${response.status}`);
  return response.json();
};

export default function App() {
  const [data, setData] = useState({});
  const [failed, setFailed] = useState({});
  const [payment, setPayment] = useState(START);

  const fetchData = useCallback(() => {
    setFailed({});
    for (const key of ['model', 'results', 'batch']) {
      load(`${key}.json`).then(value => setData(d => ({...d, [key]: value}))).catch(() => setFailed(f => ({...f, [key]: true})));
    }
  }, []);
  // Fetch the phone menu's code now. Left alone, it is only fetched on the first tap, which feels broken on a slow connection.
  useEffect(() => { import('@astryxdesign/core/MobileNav').then(m => m.MobileNav, () => {}); }, []);
  useEffect(fetchData, [fetchData]);

  const ready = data.model && data.results && data.batch;
  // A #section link can only be honoured once the sections have their height.
  useEffect(() => {
    if (ready && window.location.hash.length > 1) document.getElementById(window.location.hash.slice(1))?.scrollIntoView();
  }, [ready]);

  const tryPayment = useCallback(p => {
    setPayment(p);
    const slip = document.getElementById('slip');
    slip?.focus({preventScroll: true});
    slip?.scrollIntoView({block: 'start'});
  }, []);

  const loading = (...keys) => ({failed: keys.some(key => failed[key]), onRetry: fetchData});
  const nav = (
    <TopNav
      label="Sections" heading={<TopNavHeading heading="Recovery Desk" headingHref={base} />}
      endContent={<Button label="Code on GitHub" size="sm" href={REPO} target="_blank" rel="noopener noreferrer" />}
    >
      <TopNavItem label="Desk" href="#desk" />
      <TopNavItem label="Result" href="#result" />
      <TopNavItem label="Timing" href="#timing" />
      <TopNavItem label="Payments" href="#payments" />
      <TopNavItem label="Proof" href="#proof" />
      <TopNavItem label="Limits" href="#limits" />
    </TopNav>
  );
  return (
    <>
      <AppShell topNav={nav} contentPadding={0} mobileNav={{breakpoint: 'lg'}} height="auto" variant="section">
        <Desk model={data.model} payment={payment} onChange={setPayment} {...loading('model')} />
        <Result results={data.results} batch={data.batch} {...loading('results', 'batch')} />
        <Timing />
        <Payments batch={data.batch} onTry={tryPayment} {...loading('batch')} />
        <Proof results={data.results} {...loading('results')} />
        <Limits results={data.results} />
      </AppShell>
      <Footer />
    </>
  );
}
