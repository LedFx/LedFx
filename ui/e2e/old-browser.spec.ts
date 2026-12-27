// A tablet on the wall that gets no updates any more.
import type { Page } from '@playwright/test';
import { startProxy } from '../scripts/services.ts';
import { expect, test } from './fixtures/ledfx';

const TEXT = 'LedFx’s page can’t start in this browser';

test.use({ mayThrow: true });

/** Such a browser lacks more, but this is enough for the page not to start. */
const makeOld = (page: Page) =>
	page.addInitScript(() => Reflect.deleteProperty(Array.prototype, 'toSorted'));

test('says that the browser is too old, and what helps', async ({ page }) => {
	await makeOld(page);
	// A bookmark of LedFx 2's page
	for (const address of ['/', '/#/User', '/classic/']) {
		await page.goto(address);
		await expect(page.getByRole('heading', { name: TEXT })).toBeVisible();
		await expect(page.getByRole('main')).toHaveCount(1); // nothing of the page itself
		await expect(page.getByText('open LedFx on another phone, tablet or computer')).toBeVisible();
		await expect(page.getByRole('link')).toHaveCount(0);
	}
});

test('says so too when the script never runs, in a folder of another server too', async ({
	page,
	ledfx
}) => {
	await page.route(/\/static\/.*\.js$/, (route) => route.abort());
	const proxy = await startProxy(ledfx.url, '/ingress/Ab-1');
	await page.goto(proxy.url);
	await expect(page.getByRole('heading', { name: TEXT })).toBeVisible();
	proxy.stop();
});
