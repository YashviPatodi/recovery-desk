import {Link} from '@astryxdesign/core/Link';
import {REPO} from '../App.jsx';

export const Footer = () => (
  <footer className="footer"><div className="wrap">
    Built by <Link href="https://github.com/YashviPatodi" isExternalLink hasUnderline>Yashvi Patodi</Link> for the Razorpay AI Buildathon. The payments are simulated. An independent project, not a Razorpay product. <Link href={`${REPO}/blob/main/RESULTS.md`} isExternalLink hasUnderline>Every run</Link> and <Link href={`${REPO}/blob/main/ARCHITECTURE.md`} isExternalLink hasUnderline>how it is built</Link> are on GitHub.
  </div></footer>
);
