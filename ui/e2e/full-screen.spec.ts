// The picture of a light and nothing else: on the whole screen, and in another program by its link.
import type { Page } from '@playwright/test';
import { FIXTURE_CONFIG, startLedfx } from '../scripts/ledfx.ts';
import { pasted } from './fixtures/clipboard';
import { choose, expect, PANEL, SHELF, test } from './fixtures/ledfx';
import { isLit, pixels } from './fixtures/pixels';
import { m } from '../src/lib/paraglide/messages.js';

const isFullScreen = (page: Page) => page.evaluate(() => !!document.fullscreenElement);
const picture = (page: Page) => page.getByTestId('preview');
const enter = (page: Page) =>
	page.getByRole('button', { name: m.light_page_full_screen(), exact: true });
const leave = (page: Page) => page.getByRole('button', { name: m.full_screen_page_leave() });
const FULL = new RegExp(`#/full-screen/${PANEL}$`);
const LIGHT = new RegExp(`#/lights/${PANEL}$`);

/** Whether the picture changes: LedFx sends it. */
async function expectAlive(page: Page) {
	await expect.poll(() => isLit(picture(page))).toBe(true);
	const before = await pixels(picture(page));
	// After a restart of LedFx the last picture stays until the page has found it again.
	await expect.poll(() => pixels(picture(page)), { timeout: 20_000 }).not.toBe(before);
}

test('a double click fills the screen with a light, and another one leads back', async ({
	page
}) => {
	const sent: { type: string; id: number }[] = [];
	page.on('websocket', (socket) =>
		socket.on('framesent', ({ payload }) => sent.push(JSON.parse(String(payload))))
	);
	await page.goto('/#/');
	await page.getByRole('link', { name: 'Panel', exact: true }).click();
	await expectAlive(page);

	await picture(page).dblclick();
	await expect(page).toHaveURL(FULL);
	await expect.poll(() => isFullScreen(page)).toBe(true);
	await expectAlive(page);
	const { width, height } = (await picture(page).boundingBox())!;
	expect(height).toBe(await page.evaluate(() => innerHeight));
	expect(width).toBe(height);
	// It takes the place of the small one: LedFx sends one of them.
	const isClosed = ({ id }: { id: number }) =>
		sent.some((other) => other.type === 'close' && other.id === id);
	const asked = sent.filter(({ type }) => type === 'subscribe_virtual_preview');
	expect(asked.filter((each) => !isClosed(each))).toHaveLength(1);

	await picture(page).dblclick();
	await expect(page).toHaveURL(LIGHT);
	await expect.poll(() => isFullScreen(page)).toBe(false);
	// The light is in the history once.
	await page.goBack();
	await expect(page.getByRole('heading', { name: m.page_lights(), level: 1 })).toBeVisible();
});

test('the keyboard opens and leaves it, and so does the end of full screen', async ({ page }) => {
	await page.goto(`/#/lights/${PANEL}`);
	await enter(page).focus();
	await page.keyboard.press('Enter');
	await expect.poll(() => isFullScreen(page)).toBe(true);
	await expect(page.getByRole('heading', { name: 'Panel' })).toBeFocused();
	await page.keyboard.press('Escape');
	await expect(page).toHaveURL(LIGHT);
	await expect(page.getByRole('heading', { name: 'Panel' })).toBeFocused();

	await enter(page).click();
	await expect.poll(() => isFullScreen(page)).toBe(true);
	await page.evaluate(() => document.exitFullscreen()); // as the browser does at Escape
	await expect(page).toHaveURL(LIGHT);
});

test('a wide matrix keeps its shape', async ({ page, request }) => {
	const setRows = (rows: number) =>
		request.patch(`/api/v2/virtuals/${PANEL}`, { data: { config: { rows } } });
	await setRows(4);
	try {
		await page.goto(`/#/full-screen/${PANEL}`);
		await expect.poll(() => isLit(picture(page))).toBe(true);
		const { width, height } = (await picture(page).boundingBox())!;
		expect(width).toBe(1440);
		expect(width / height).toBeCloseTo(64 / 4);
	} finally {
		await setRows(16);
	}
});

test('its link is in the menu of the light', async ({ page }) => {
	await page.goto(`/#/lights/${PANEL}`);
	// As browsers have it on http://192.0.2.1:8888.
	await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { value: undefined }));
	await choose(page, 'Panel', m.more_menu_copy_link());
	await expect(page.getByText(m.copy_button_done())).toBeVisible();
	expect(await pasted(page)).toBe(new URL(`/#/full-screen/${PANEL}`, page.url()).href);
});

test('in OBS: only the picture, without a click, also after LedFx was away', async ({ page }) => {
	test.slow();
	await page.addInitScript(() => localStorage.setItem('ledfx-ui:previews-paused', 'true'));
	const first = await startLedfx({ config: FIXTURE_CONFIG });
	const port = Number(new URL(first.url).port);
	await page.goto(`${first.url}/#/full-screen/${PANEL}`);
	await expectAlive(page);
	const expectNothingElse = async () => {
		await expect(leave(page)).toHaveCSS('opacity', '0');
		await expect(page.getByRole('status')).toHaveCount(0);
		await expect(page.locator('body')).toHaveText(/^\s*Panel\s*$/); // for screen readers
	};
	await expectNothingElse();
	await first.stop();
	await page.waitForTimeout(1000);
	await expectNothingElse();
	const second = await startLedfx({ config: FIXTURE_CONFIG, port });
	try {
		await expectAlive(page);
		await expectNothingElse();
	} finally {
		await second.stop();
	}
});

test.describe('on a phone whose browser has no full screen', () => {
	test.use({ viewport: { width: 390, height: 800 }, hasTouch: true, isMobile: true });

	test('the button fills the window, and two quick taps do nothing', async ({ page }) => {
		await page.addInitScript(() => {
			Reflect.deleteProperty(Element.prototype, 'requestFullscreen');
		});
		await page.goto(`/#/lights/${SHELF}`);
		await picture(page).dispatchEvent('dblclick');
		await enter(page).tap();
		await expect(page).toHaveURL(/full-screen/);
		await expect(page.getByRole('navigation')).toHaveCount(0);
		await expect(leave(page)).toHaveCSS('opacity', '0', { timeout: 10_000 });
		await picture(page).tap(); // shows the button
		await picture(page).dispatchEvent('dblclick');
		await expect(leave(page)).toHaveCSS('opacity', '1');
		await leave(page).tap();
		await expect(enter(page)).toBeVisible();
	});

	test('Back leads to the light, and then to the list', async ({ page }) => {
		await page.addInitScript(() => {
			Reflect.deleteProperty(Element.prototype, 'requestFullscreen');
		});
		await page.goto('/#/');
		await page.getByRole('link', { name: 'Shelf strip', exact: true }).tap();
		await enter(page).tap();
		await expect(page).toHaveURL(/full-screen/);
		await page.goBack();
		await expect(enter(page)).toBeVisible();
		await page.goBack();
		await expect(page.getByRole('heading', { name: m.page_lights(), level: 1 })).toBeVisible();
	});
});
