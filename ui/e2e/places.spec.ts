// Other tests trust watchPlaces to see whatever moves, and only that.
import { expect, test } from './fixtures/ledfx';
import { placesSeen, watchPlaces } from './fixtures/places';
import { m } from '../src/lib/paraglide/messages.js';

test('pressing a button moves nothing, but a page that moves by a pixel is seen', async ({
	page
}) => {
	await page.goto('/#/about');
	const main = page.getByRole('main');
	const check = main.getByRole('button', { name: m.update_check_button(), exact: true });
	await expect(check).toBeVisible();
	await page.evaluate(() => document.fonts.ready);
	await watchPlaces(page);

	await check.hover();
	await page.mouse.down();
	await expect(page.locator('button:active')).toHaveCount(1);
	expect(await placesSeen(page)).toHaveLength(1);

	// While the button is still held down.
	await main.evaluate((it) => (it.style.marginTop = '1px'));
	expect(await placesSeen(page)).toHaveLength(2);
});
