import { fileURLToPath } from 'node:url';
import { defineConfig, loadEnv } from 'vite';

const repoRoot = fileURLToPath(new URL('../../', import.meta.url));

export default defineConfig(({ command, mode }) => {
  if (command !== 'serve') return {};
  const { WEB_DEV_API_URL, WEB_PORT } = loadEnv(mode, repoRoot, 'WEB_');
  return {
    server: {
      proxy: {
        '/api': WEB_DEV_API_URL || `http://127.0.0.1:${WEB_PORT || '8080'}`,
      },
    },
  };
});
