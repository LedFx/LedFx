// A tablet on the wall that gets no updates any more.
import { startProxy } from '../scripts/services.ts';
import { expect, test } from './fixtures/ledfx';

const TEXT = 'LedFx’s page can’t start in this browser';

test('says that the browser is too old, and leads to the classic page', async ({ page }) => {
	await page.addInitScript(() => Reflect.deleteProperty(Array.prototype, 'toSorted'));
	await page.goto('/');
	await expect(page.getByRole('heading', { name: TEXT })).toBeVisible();
	await expect(page.getByRole('main')).toHaveCount(1); // nothing of the page itself
	await page.getByRole('link', { name: 'classic page' }).click();
	await expect(page).toHaveURL(/\/classic\//);
});

test('says so too when the script never runs, in a folder of another server too', async ({
	page,
	ledfx
}) => {
	await page.route(/\/static\/.*\.js$/, (route) => route.abort());
	const proxy = await startProxy(ledfx.url, '/ingress/Ab-1');
	await page.goto(proxy.url);
	await expect(page.getByRole('heading', { name: TEXT })).toBeVisible();
	// It would be blank there.
	await expect(page.getByRole('link', { name: 'classic page' })).toHaveCount(0);
	proxy.stop();
});
