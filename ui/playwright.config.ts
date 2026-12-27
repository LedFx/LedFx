import { defineConfig, devices } from '@playwright/test';

// E2E_BROWSER="Desktop Firefox" or "Desktop Safari" tries another browser.
// Run it with "npm run e2e": that builds the UI and starts everything in a network namespace with
// only loopback. Each worker has its own LedFx (e2e/fixtures/ledfx.ts).
const device = devices[process.env.E2E_BROWSER || 'Desktop Chrome']!;
export default defineConfig({
	testDir: 'e2e',
	outputDir: 'test-results',
	forbidOnly: !!process.env.CI,
	fullyParallel: false,
	// Each has a LedFx of its own. GitHub's computers have four cores, but one WebKit alone keeps more than one busy.
	workers: process.env.E2E_BROWSER ? 2 : 4,
	reporter: [['list'], ['html', { open: 'never' }]],
	timeout: process.env.E2E_BROWSER ? 90_000 : 30_000, // the others are slower. A long test takes a multiple.
	use: {
		...device,
		// The others don't know these, and copy without them.
		permissions:
			device.defaultBrowserType === 'chromium' ? ['clipboard-read', 'clipboard-write'] : [],
		viewport: { width: 1440, height: 900 },
		colorScheme: 'dark',
		// Every step with its page, but what a canvas showed is missing. A picture of each
		// frame would have it, and cost a quarter of the computing time: true to look closer.
		trace: { mode: 'retain-on-failure', screenshots: false },
		screenshot: 'only-on-failure'
	}
});
