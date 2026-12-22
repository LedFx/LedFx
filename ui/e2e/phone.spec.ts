// A page wider than the screen has its navigation out of sight.
import { expect, lights, read, test } from './fixtures/ledfx';
import { everyPage, wider } from './fixtures/pages';

test.use({ viewport: { width: 320, height: 640 }, hasTouch: true, isMobile: true });

const wider = (page: Page) =>
	page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test('every entry of the menu fits, with its name in full', async ({ page }) => {
	await page.goto('/#/');
	const links = page.getByRole('navigation', { name: 'Main' }).getByRole('link');
	await expect(links).toHaveCount(6);
	let right = 0;
	for (const link of await links.all()) {
		const box = (await link.boundingBox())!;
		expect(box.x, await link.innerText()).toBeGreaterThanOrEqual(right);
		right = box.x + box.width;
		expect(
			await link.evaluate((each) => each.scrollWidth - each.clientWidth),
			await link.innerText()
		).toBeLessThanOrEqual(0);
	}
	expect(right).toBeLessThanOrEqual(320);
});

test('no page is wider than a phone, whatever things are called', async ({ page, request }) => {
	test.setTimeout(120_000);
	// Words, and one that can't be broken.
	const long = (name: string) =>
		`${name} behind the television in the living room ${'x'.repeat(40)}`;
	const rename = (path: string, name: string) =>
		request.patch(path, { data: { config: { name } } });

	const virtuals = await lights(request);
	const devices: { id: string; name: string }[] = await read(request, '/api/v2/devices');
	const all = [
		...virtuals.map(({ id, name }) => ({ path: `/api/v2/virtuals/${id}`, name })),
		...devices.map(({ id, name }) => ({ path: `/api/v2/devices/${id}`, name }))
	];
	for (const { path, name } of all) expect(await rename(path, long(name))).toBeOK();
	const pages = await everyPage(request, long);
	const full = await request.post('/api/v2/scenes', {
		data: {
			name: long('Everywhere'),
			virtuals: virtuals.map(({ id }) => ({ virtual_id: id, action: 'ignore' }))
		}
	});
	expect(full).toBeOK();

	for (const address of pages.addresses) {
		await page.goto(address);
		await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
		await page.waitForTimeout(300); // what LedFx answers for this page
		expect.soft(await wider(page), address).toBeLessThanOrEqual(0);
	}

	await request.delete(`/api/v2/scenes/${(await full.json()).id}`);
	await pages.clear();
	for (const { path, name } of all) expect(await rename(path, name)).toBeOK();
});
