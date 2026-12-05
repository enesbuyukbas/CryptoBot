import { test } from 'node:test';
import assert from 'node:assert/strict';
import { hostingConfig } from './hosting-config.mjs';

test('hosting build requires a safe HTTPS API origin', () => {
  for (const value of [undefined, '', 'http://api.example.com', 'https://user:pass@api.example.com', 'https://api.example.com/api', 'https://api.example.com/?secret=x', 'https://api.example.com/#x']) {
    assert.throws(() => hostingConfig(value));
  }
});
test('normalizes the API origin without including credentials', () => {
  assert.equal(hostingConfig('https://api.example.com/'), 'window.__TRENDIEPILOT_CONFIG__ = {"apiBaseUrl":"https://api.example.com"};\n');
});
