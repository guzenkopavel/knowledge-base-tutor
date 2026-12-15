import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, fileURLToPath(new URL('../..', import.meta.url)), ['PORT']);
  const target = '127.0.0.1:' + (process.env.PORT || env.PORT || '4317');
  return {
    plugins: [react()],
    server: {
      proxy: {
        '/api': 'http://' + target,
        '/ws': { target: 'ws://' + target, ws: true },
      },
    },
  };
});
