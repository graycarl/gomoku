import { fileURLToPath } from 'node:url';
import { defineConfig, devices } from '@playwright/test';

const root = fileURLToPath(new URL('../..', import.meta.url));
const baseURL = 'http://127.0.0.1:8000/gomoku/';
const iPad = devices['iPad (gen 7)'];

export default defineConfig({
  testDir: '.',
  timeout: 45_000,
  expect: { timeout: 15_000 },
  workers: 2,
  use: {
    baseURL,
    actionTimeout: 10_000,
    navigationTimeout: 15_000,
    trace: 'retain-on-failure',
  },
  projects: ['chromium', 'webkit'].map(browserName => ({
    name: browserName,
    use: { ...iPad, browserName },
  })),
  webServer: {
    cwd: root,
    command: 'uv run --locked python web/serve.py',
    url: baseURL,
    reuseExistingServer: !process.env.CI,
    timeout: 15_000,
  },
});
