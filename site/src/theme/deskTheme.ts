import {defineTheme} from '@astryxdesign/core/theme';
import {themePalette} from '@astryxdesign/core/palette';

export const colorModes = ['light'];

/** A payment slip on a yellow counter: heavy wide type, one blue for money the agent caused. */
export const deskTheme = defineTheme({
  name: 'desk',
  palette: themePalette({
    accent: '#1f35e0', neutral: '#6b6776', danger: '#c4261d', warning: '#8a5a00', success: '#1f35e0',
    recipe: 'astryx-oklch-v2',
  }),
  typography: {
    scale: {base: 16, ratio: 1.2},
    body: {family: 'Archivo Variable', fallbacks: 'system-ui, sans-serif'},
    heading: {family: 'Archivo Variable', fallbacks: 'system-ui, sans-serif', weight: '700'},
    code: {family: 'ui-monospace', fallbacks: 'monospace'},
  },
  radius: {base: 8, multiplier: 1},
  tokens: {
    '--color-background-body': ['#ffffff', '#ffffff'],
    '--color-background-surface': ['#ffffff', '#ffffff'],
    '--color-text-primary': ['#17141f', '#17141f'],
    '--color-text-secondary': ['#55505f', '#55505f'],
  },
});
