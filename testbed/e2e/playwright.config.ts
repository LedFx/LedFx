import { defineConfig, devices } from '@playwright/test';
import { LEDFX } from './fixtures.ts';

// "node testbed.ts up" has started everything. One worker: there is one LedFx, and one of each service.
export default defineConfig({
	testDir: '.',
	outputDir: '../test-results',
	workers: 1,
	reporter: [['list']],
	timeout: 90_000,
	expect: { timeout: 15_000 },
	use: {
		...devices['Desktop Chrome'],
		baseURL: LEDFX,
		viewport: { width: 1440, height: 900 },
		trace: 'retain-on-failure'
	}
});
