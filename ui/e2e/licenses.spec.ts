import { faults } from './fixtures/faults';
import { expect, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

test('shows whose work LedFx and its page are, and reads a text once somebody wants it', async ({
	page
}) => {
	const read: string[] = [];
	page.on('request', (request) => {
		const [, id] = /\/api\/v2\/licenses\/(.+)$/.exec(request.url()) ?? [];
		if (id) read.push(id);
	});
	await page.goto('/#/licenses');
	const ledfx = page.getByRole('region', { name: m.licenses_page_ledfx() });
	const inPage = page.getByRole('region', { name: m.licenses_page_page() });
	await expect(ledfx.getByRole('button', { name: /^aiohttp [\d.]+ Apache/ })).toBeVisible();
	// From the scripts, the styles, what was copied, and the tools that build it.
	for (const work of ['svelte 5', 'tailwindcss', '@fontsource-variable/geist', 'shadcn-svelte'])
		await expect(inPage.getByRole('button', { name: work })).toBeVisible();
	await expect(inPage.getByRole('button', { name: /^(Simple Icons|vite) / })).toHaveCount(2);

	const search = page.getByRole('searchbox', { name: m.licenses_page_search() });
	await search.fill('NumPy');
	await expect(inPage).toBeHidden();
	expect(read).toEqual([]);
	await search.press('Tab');
	await page.keyboard.press('Enter');
	const text = page.getByRole('region', { name: m.license_row_text({ name: 'numpy' }) });
	await expect(text).toContainText('Redistribution and use');
	expect(read).toEqual(['numpy']);
	expect(await faults(page)).toEqual([]);
	// Its link, then the text, which the keyboard scrolls.
	await page.keyboard.press('Tab');
	await page.keyboard.press('Tab');
	await expect(text).toBeFocused();

	await search.fill('OFL');
	await inPage.getByRole('button', { name: /geist/ }).click();
	await expect(inPage.getByRole('region')).toContainText('SIL OPEN FONT LICENSE');

	await search.fill('nobody made this');
	await expect(
		page.getByText(m.licenses_page_no_match({ search: 'nobody made this' }))
	).toBeVisible();
	await page.getByRole('button', { name: m.action_show_all() }).click();
	await expect(search).toBeFocused();
	await expect(inPage).toBeVisible();
});
