import { writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export function hostingConfig(raw) {
  if (!raw) throw new Error('API_BASE_URL is required for a hosting build.');
  const url = new URL(raw);
  if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash || url.pathname !== '/') {
    throw new Error('API_BASE_URL must be an HTTPS origin without credentials, path, query or fragment.');
  }
  return `window.__TRENDIEPILOT_CONFIG__ = ${JSON.stringify({ apiBaseUrl: url.origin })};\n`;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const config = hostingConfig(process.env.API_BASE_URL);
  if (!process.argv.includes('--check'))
    writeFileSync(new URL('../dist/frontend/browser/hosting-config.js', import.meta.url), config);
}
