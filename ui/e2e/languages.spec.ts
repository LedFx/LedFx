import type { Page } from '@playwright/test';
import { startLedfx } from '../scripts/ledfx.ts';
import { buildTestLanguage, TEST_LANGUAGE } from '../scripts/test-language.ts';
import { expect, test as base } from './fixtures/ledfx';
import { everyPage } from './fixtures/pages';
import { m } from '../src/lib/paraglide/messages.js';

/** With a page and a LedFx that have two languages. */
const test = base.extend<object, { ledfx: Awaited<ReturnType<typeof startLedfx>> }>({
	ledfx: [
		async ({ config }, use) => {
			const ledfx = await startLedfx({ config, ...(await buildTestLanguage()) });
			await use(ledfx);
			await ledfx.stop();
		},
		{ scope: 'worker', timeout: 120_000 }
	]
});

/** Every piece of text that shows, and every name that only a screen reader says. */
const texts = (page: Page) =>
	page.evaluate(() => {
		const found: string[] = [];
		// The browser writes the times, as people do where it is.
		const stays = 'script, style, time, [translate=no]';
		const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
		while (walker.nextNode()) {
			const { parentElement, data } = walker.currentNode as Text;
			if (parentElement?.checkVisibility() && !parentElement.closest(stays)) found.push(data);
		}
		for (const name of ['aria-label', 'placeholder', 'title', 'alt'])
			for (const each of document.querySelectorAll(`[${name}]`))
				if (!each.closest(stays)) found.push(each.getAttribute(name)!);
		return found;
	});

/** What of a text is outside the marks of the made-up language. A link in a sentence cuts it in pieces. */
function unmarked(text: string): string[] {
	const rest = text
		.replace(/\[[^[\]]*\]/g, ' ')
		.replace(/\[[^[\]]*$/, ' ')
		.replace(/^[^[\]]*\]/, ' ')
		.split('·') // a bare list, which can have a name of LedFx's
		.map((each) => each.trim());
	return rest.filter((each) => /[a-z]{2}/i.test(each) && !/[áéíóú]/.test(each));
}

/** An answer of LedFx without the parts whose names it translates. */
function namesThatStay(path: string, body: unknown): unknown {
	if (path.endsWith('/effect-node-types')) return null;
	if (!Array.isArray(body)) return body;
	if (path.endsWith('/colors')) return body.filter(({ builtin }) => !builtin);
	if (path.endsWith('/schemas')) return body.filter(({ kind }) => kind !== 'now_playing');
	return body;
}

test('a text that is translated only in part counts', () => {
	expect(unmarked('[Sávé] changes')).toEqual(['changes']);
	expect(unmarked('Save changes')).toEqual(['Save changes']);
	expect(unmarked('Dummy · [48 LÉDs]')).toEqual(['Dummy']);
	for (const text of ['[Sávé chángés]', '[Séé ', 'thé tópíc', '.]', '[Ón] · [Óff]', '12'])
		expect(unmarked(text), text).toEqual([]);
});

test('somebody chooses a language, and every text of the page is in it', async ({
	page,
	request
}) => {
	test.setTimeout(4 * test.info().timeout);
	// Names stay as they are. A key is called so everywhere, and these are an example and a default.
	const said = new Set(['alt+t', 'music.local', 'ledfx']);
	const remember = (value: unknown): void => {
		if (typeof value !== 'object' || !value) return;
		for (const [key, each] of Object.entries(value)) {
			// A label is what somebody calls a setting of their own effect.
			if ((key === 'name' || key === 'label') && typeof each === 'string')
				said.add(each.toLowerCase());
			remember(each);
		}
	};
	const answers: Promise<void>[] = [];
	page.on('response', (response) => {
		const isJson = response.headers()['content-type']?.includes('json');
		if (!response.url().includes('/api/v2/') || !isJson) return;
		const { pathname } = new URL(response.url());
		const body = response.json().catch(() => null);
		answers.push(body.then((each) => remember(namesThatStay(pathname, each))));
	});

	await page.goto('/#/settings');
	await expect(page.locator('html')).toHaveAttribute('lang', 'en');
	const heading = page.getByRole('heading', { level: 1 });
	await expect(heading).toHaveText(m.page_settings());
	const kept = () => page.evaluate(() => localStorage.getItem('ledfx-ui:language'));
	expect(await kept()).toBeNull(); // nobody has chosen yet
	await page.getByRole('combobox', { name: m.language_choice_title() }).click();
	const other = page.getByRole('option', { name: /Pseudo|XA/ });
	said.add((await other.innerText()).toLowerCase());
	await other.click();
	await expect(heading).not.toHaveText(m.page_settings());
	await expect(page.locator('html')).toHaveAttribute('lang', TEST_LANGUAGE);
	expect(await kept()).toBe(TEST_LANGUAGE);

	const { addresses, clear } = await everyPage(request);
	const left: Record<string, string[]> = {};
	for (const address of addresses) {
		await page.goto(address);
		await expect(heading).toBeVisible();
		await page.waitForLoadState('networkidle');
		const shown = await texts(page);
		await Promise.all(answers); // the page can show a name before the test has read it
		const loose = shown.flatMap(unmarked).filter((text) => !said.has(text.toLowerCase()));
		if (loose.length > 0) left[address] = [...new Set(loose)];
	}
	await clear();
	expect(left).toEqual({});
});
