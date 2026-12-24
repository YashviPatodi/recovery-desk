import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  base: '/recovery-desk/',
  plugins: [react()],
  test: {environment: 'node'},
});
