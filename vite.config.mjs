import { defineConfig } from 'vite';

// Vite serves the UI only; all /api requests are handled by Python/FastAPI.
const proxy = { '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true, timeout: 65000, proxyTimeout: 65000 } };
// Python dependencies, private indexes and test artifacts are not frontend inputs.
const ignored = ['**/.venv/**', '**/data/**', '**/backend/**', '**/evals/**', '**/alembic/**'];
export default defineConfig({
  optimizeDeps: { entries: ['index.html'], holdUntilCrawlEnd: false },
  server: { host: '127.0.0.1', port: 5173, strictPort: true, proxy, watch: { ignored } },
  preview: { host: '127.0.0.1', proxy }
});
