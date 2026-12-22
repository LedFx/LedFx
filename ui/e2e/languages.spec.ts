import type { Page } from '@playwright/test';
import { startLedfx } from '../scripts/ledfx.ts';
import { buildTestLanguage, TEST_LANGUAGE } from '../scripts/test-language.ts';
import { expect, test as base } from './fixtures/ledfx';
import { everyPage } from './fixtures/pages';

/** With a page that has two languages. */
const test = base.extend<object, { ledfx: Awaited<ReturnType<typeof startLedfx>> }>({
	ledfx: [
		async ({ config }, use) => {
			const ledfx = await startLedfx({ config, page: await buildTestLanguage() });
			await use(ledfx);
			await ledfx.stop();
		},
		{ scope: 'worker', timeout: 120_000 }
	]
});

/** What shows, piece by piece, without the marks of the made-up language. */
const unmarked = (page: Page) =>
	page.evaluate(() => {
		const texts: string[] = [];
		const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
		while (walker.nextNode()) {
			const { parentElement, data } = walker.currentNode as Text;
			const text = data.trim();
			if (
				!parentElement?.checkVisibility() ||
				parentElement.closest('script, style, [translate=no]')
			)
				continue;
			if (/[a-z]{2}/i.test(text) && !/[[\]áéíóú]/.test(text)) texts.push(text);
		}
		for (const each of document.querySelectorAll('[aria-label], [placeholder], [title], [alt]')) {
			for (const name of ['aria-label', 'placeholder', 'title', 'alt']) {
				const text = each.getAttribute(name) ?? '';
				if (/[a-z]{2}/i.test(text) && !/[[\]áéíóú]/.test(text)) texts.push(text);
			}
		}
		return texts;
	});

test('somebody chooses a language, and every text of the page is in it', async ({
	page,
	request
}) => {
	test.setTimeout(120_000);
	// What LedFx says is LedFx's.
	const said = new Set([await page.evaluate(() => navigator.userAgent.toLowerCase())]);
	const remember = (value: unknown): void => {
		if (typeof value === 'string') said.add(value.toLowerCase());
		else if (typeof value === 'object' && value) {
			for (const [key, each] of Object.entries(value)) {
				said.add(key.toLowerCase());
				remember(each);
			}
		}
	};
	page.on('response', async (response) => {
		const isJson = response.headers()['content-type']?.includes('json');
		if (response.url().includes('/api/v2/') && isJson)
			remember(await response.json().catch(() => null));
	});

	await page.goto('/#/settings');
	await expect(page.locator('html')).toHaveAttribute('lang', 'en');
	const heading = page.getByRole('heading', { level: 1 });
	await expect(heading).toHaveText('Settings');
	await page.getByRole('combobox', { name: 'Language' }).click();
	const other = page.getByRole('option', { name: /Pseudo|XA/ });
	said.add((await other.innerText()).toLowerCase());
	await other.click();
	await expect(heading).toHaveText('[Séttíngs]');
	await expect(page.locator('html')).toHaveAttribute('lang', TEST_LANGUAGE);

	const { addresses, clear } = await everyPage(request);
	const left: Record<string, string[]> = {};
	for (const address of addresses) {
		await page.goto(address);
		await expect(heading).toBeVisible();
		await page.waitForLoadState('networkidle');
		const texts = (await unmarked(page)).filter((text) => !said.has(text.toLowerCase()));
		if (texts.length > 0) left[address] = [...new Set(texts)];
	}
	await clear();
	expect(left).toEqual({});
});
