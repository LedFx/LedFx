// Looking at something must never change it.
import type { Page } from '@playwright/test';
import { DESK, expect, read, test } from './fixtures/ledfx';
import { everyPage } from './fixtures/pages';

/**
 * What the page asks LedFx for besides reading. A draft doesn't count: the editor is there to show one
 * on its light, and LedFx stores nothing of it.
 */
function writes(page: Page): string[] {
	const seen: string[] = [];
	page.on('request', (request) => {
		if (request.method() !== 'GET' && !request.url().includes('/api/v2/effect-drafts')) {
			seen.push(`${request.method()} ${request.url()} ${request.postData() ?? ''}`);
		}
	});
	return seen;
}

test('opening a page changes nothing', async ({ page, request }) => {
	test.setTimeout(120_000);
	// Halfway between two steps of their sliders, which have to stand somewhere.
	const before = await read(request, '/api/v2/config');
	const between = { global_brightness: 0.625, audio: { min_volume: 0.125 } };
	expect(await request.patch('/api/v2/config', { data: between })).toBeOK();
	const pages = await everyPage(request);
	const seen = writes(page);
	for (const address of pages.addresses) {
		await page.goto(address);
		await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
		await page.waitForTimeout(300); // what LedFx answers for this page
		expect.soft(seen.splice(0), address).toEqual([]);
	}
	await pages.clear();
	const { global_brightness, audio } = before;
	const data = { global_brightness, audio: { min_volume: audio.min_volume } };
	expect(await request.patch('/api/v2/config', { data })).toBeOK();
});

test('opening the form of any effect changes nothing', async ({ page, request }) => {
	test.setTimeout(180_000);
	const effect = `/api/v2/virtuals/${DESK}/effect`; // it has none
	const schemas: { type: string }[] = await read(request, '/api/v2/schemas/effect');
	expect(schemas.length).toBeGreaterThan(50);
	const seen = writes(page);
	for (const { type } of schemas) {
		expect(await request.put(effect, { data: { type } }), type).toBeOK();
		await page.goto('/#/about');
		await page.goto(`/#/lights/${DESK}`);
		await expect(page.locator('[data-field]').first(), type).toBeVisible();
		await page.waitForTimeout(150);
		expect.soft(seen.splice(0), type).toEqual([]);
	}
	await request.delete(effect);
});
