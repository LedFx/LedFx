// A page wider than the screen has its navigation out of sight.
import type { Locator } from '@playwright/test';
import { expect, lights, read, SHELF, test } from './fixtures/ledfx';
import { measure } from './fixtures/frame-rate';
import { play } from './fixtures/now-playing';
import { everyPage, wider } from './fixtures/pages';
import { addScene, removeScene } from './fixtures/scenes';
import { m } from '../src/lib/paraglide/messages.js';
import { typeName } from './fixtures/names';

test.use({ viewport: { width: 320, height: 640 }, hasTouch: true, isMobile: true });

test('every entry of the menu fits, with its name in full', async ({ page }) => {
	await page.goto('/#/');
	const links = page
		.getByRole('navigation', { name: m.app_shell_main_navigation() })
		.getByRole('link');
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

test('the settings open at their start, and the effects where you left them', async ({
	page,
	request
}) => {
	await page.goto(`/#/lights/${SHELF}`);
	const show = page.getByRole('group', { name: m.light_page_show() });
	const effect = page.getByRole('button', { name: typeName('effect', 'water'), exact: true });
	const settings = page.getByRole('region', { name: m.light_page_settings() });
	const title = settings.getByRole('heading', { name: typeName('effect', 'water') });
	/** The preview and the switcher stay at the top, over what is scrolled under them. */
	const underSwitcher = async (what: Locator) => {
		const { y, height } = (await show.boundingBox())!;
		return (await what.boundingBox())!.y - y - height;
	};

	await effect.click();
	await expect(title).toBeInViewport();
	expect(await underSwitcher(title)).toBeGreaterThan(0);

	await page.evaluate(() => scrollBy(0, 300));
	await show.getByRole('button', { name: m.shared_effects() }).click();
	await expect(effect).toBeInViewport();
	expect(await underSwitcher(effect)).toBeGreaterThan(0);

	await show.getByRole('button', { name: m.light_page_settings() }).click();
	await expect(title).toBeInViewport();
	expect(await underSwitcher(title)).toBeGreaterThan(0);
	await request.put(`/api/v2/virtuals/${SHELF}/effect`, { data: { type: 'rainbow' } });
});

test('a note that comes over the settings covers none of them', async ({ page, request }) => {
	let isSlow = false;
	await measure(page, () => (isSlow ? { fps: 22, render_ms_average: 40 } : {}));
	await page.goto(`/#/lights/${SHELF}`);
	const top = page.getByRole('group', { name: m.light_page_show() });
	const settings = page.getByRole('region', { name: m.light_page_settings() });
	const note = page.getByRole('listitem').filter({ hasText: m.frame_rate_advice_effect() });
	const between = async () => {
		const { y, height } = (await top.boundingBox())!;
		return Math.round((await settings.boundingBox())!.y - y - height);
	};

	await page.getByRole('button', { name: typeName('effect', 'water'), exact: true }).click();
	await expect(
		settings.getByRole('heading', { name: typeName('effect', 'water') })
	).toBeInViewport();
	const before = await between();
	expect(before).toBeGreaterThan(0);
	isSlow = true;
	await expect(note).toBeVisible({ timeout: 15_000 });
	expect(await between()).toBe(before);
	isSlow = false;
	await expect(note).toBeHidden({ timeout: 15_000 });
	expect(await between()).toBe(before);
	await request.put(`/api/v2/virtuals/${SHELF}/effect`, { data: { type: 'rainbow' } });
});

test('no page is wider than a phone, whatever things are called', async ({ page, request }) => {
	test.setTimeout(4 * test.info().timeout);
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
		const title = page.getByRole('heading', { level: 1 });
		await expect(title).toBeVisible();
		await page.waitForTimeout(300); // what LedFx answers for this page
		expect.soft(await wider(page), address).toBeLessThanOrEqual(0);
		if (address.includes('/full-screen/')) continue; // only screen readers get its title
		const cut = await title.evaluate((h1) => h1.scrollWidth - h1.clientWidth);
		expect.soft(cut, `the title of ${address}`).toBeLessThanOrEqual(0);
	}

	await page.goto(pages.addresses.find((address) => address.includes('/integrations/'))!);
	const desk = page.getByRole('region', { name: m.integration_guides_desk_use() });
	await desk.getByRole('button', { name: m.action_add(), exact: true }).click();
	const dialog = page.getByRole('dialog');
	// Playwright's phone in Firefox sends no pointer events for a click, only for a tap.
	await dialog.getByLabel(m.dmx_link_dialog_venue()).tap();
	await page.getByRole('option', { name: long('Stage') }).tap();
	await expect(dialog.getByLabel(m.dmx_link_dialog_venue())).toContainText('Stage');
	expect(await dialog.evaluate((it) => it.scrollWidth - it.clientWidth)).toBeLessThanOrEqual(0);

	await request.delete(`/api/v2/scenes/${(await full.json()).id}`);
	await pages.clear();
	for (const { path, name } of all) expect(await rename(path, name)).toBeOK();
});

test('no page is wider than a phone, whatever song plays', async ({ page, request }) => {
	const title = 'Bohemian Rhapsody - Remastered 2011 (Live at the Rainbow Theatre)';
	const song_id = '2JRo0gjbX4GrCqBYdRohoo';
	const made = await request.post('/api/v2/integrations', {
		data: { type: 'spotify', config: { name: 'Spotify' }, active: false }
	});
	const { id } = await made.json();
	const scene_id = await addScene(request, 'Calm', SHELF, 'rainbow');
	const moment = { scene_id, title, artist: title, duration_ms: 225_000, position_ms: 65_000 };
	expect(await request.post('/api/v2/song-moments', { data: moment })).toBeOK();
	await play(page, () => ({ track: { title, artist: title, song_id, position_ms: 1000 } }));
	for (const address of [`integrations/${id}`, 'audio', 'now-playing']) {
		await page.goto(`/#/${address}`);
		await expect(page.getByText(title).first()).toBeVisible();
		expect(await wider(page), address).toBeLessThanOrEqual(0);
	}
	await request.delete(`/api/v2/integrations/${id}`);
	await removeScene(request, scene_id);
});

test('a long name in the title of a dialog leaves the button to close it free', async ({
	page,
	request
}) => {
	const name = `Freitagabend mit allen Lichtern und ${'x'.repeat(40)}`;
	const id = await addScene(request, name, SHELF, 'rainbow');
	await page.goto('/#/scenes');
	await page.getByRole('button', { name: m.shared_more_for({ name }) }).tap();
	await page.getByRole('menuitem', { name: m.action_remove_more() }).tap();
	const dialog = page.getByRole('dialog');
	const words = await dialog.getByRole('heading').evaluate((title) => {
		const range = document.createRange();
		range.selectNodeContents(title);
		return Math.max(...[...range.getClientRects()].map(({ right }) => right));
	});
	const close = (await dialog.getByRole('button', { name: m.action_close() }).boundingBox())!;
	expect(words).toBeLessThanOrEqual(close.x);
	await removeScene(request, id);
});
