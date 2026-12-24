import {createRoot} from 'react-dom/client';
import {Theme} from '@astryxdesign/core/theme';
import {InternationalizationProvider} from '@astryxdesign/core/i18n';
import '@astryxdesign/core/reset.css';
import '@astryxdesign/core/astryx.css';
import '@fontsource-variable/archivo/standard.css';
import {deskTheme} from './theme/desk.js';
import './theme/desk.css';
import './styles.css';
import App from './App.jsx';

createRoot(document.getElementById('root')).render(
  <InternationalizationProvider locale="en-GB">
    <Theme theme={deskTheme} mode="light"><App /></Theme>
  </InternationalizationProvider>,
);
