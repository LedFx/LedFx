// What a machine can find: contrast, names, roles, headings. Whether a page makes sense when it is
// read aloud still needs a person.
import { expect, PANEL, test } from './fixtures/ledfx';
import { faults } from './fixtures/faults';
import { everyPage } from './fixtures/pages';

for (const colorScheme of ['dark', 'light'] as const) {
	test(`every page can be read and used, ${colorScheme}`, async ({ page, request }) => {
		test.setTimeout(4 * test.info().timeout);
		await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
		const before = await (await request.get(`/api/v2/virtuals/${PANEL}/effect`)).json();
		await request.put(`/api/v2/virtuals/${PANEL}/effect`, { data: { type: 'imagespin' } });
		const pages = await everyPage(request);
		const saved = { name: 'Dusk', value: '#4b0082' };
		const dusk = await (await request.post('/api/v2/colors', { data: saved })).json();

		for (const address of pages.addresses) {
			await page.goto(address);
			await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
			expect.soft(await faults(page), address).toEqual([]);
		}

		await page.goto(`/#/lights/${PANEL}`);
		await page.getByRole('button', { name: /^Picture/ }).click();
		await expect(page.getByRole('button', { name: 'Beating heart' })).toBeVisible();
		expect.soft(await faults(page), 'the pictures').toEqual([]);

		await page.goto('/#/colors');
		await page.getByRole('button', { name: 'Dusk', exact: true }).click();
		await expect(page.getByRole('dialog')).toBeVisible();
		expect.soft(await faults(page), 'a color of your own').toEqual([]);

		await request.delete(`/api/v2/colors/${dusk.id}`);
		await pages.clear();
		await request.put(`/api/v2/virtuals/${PANEL}/effect`, {
			data: { type: before.type, config: before.config }
		});
	});
}

test('a screen reader hears that the page loads', async ({ page }) => {
	const answer = Promise.withResolvers<void>();
	await page.route('**/api/v2/**', async (route) => {
		await answer.promise;
		await route.continue();
	});
	await page.goto('/#/');
	await expect(page.getByRole('main')).toMatchAriaSnapshot('- text: Loading');
	answer.resolve();
	await expect(page.getByRole('heading', { name: 'Lights', level: 1 })).toBeVisible();
	await expect(page.getByText('Loading', { exact: true })).toHaveCount(0);
});
