// The picture of a light or a device and nothing else: on the whole screen, and in another program by its link.
import { readFileSync, writeFileSync } from 'node:fs';
import type { Page } from '@playwright/test';
import { FIXTURE_CONFIG, startLedfx } from '../scripts/ledfx.ts';
import { pasted } from './fixtures/clipboard';
import { choose, expect, PANEL, SHELF, test } from './fixtures/ledfx';
import { colorsOf, isLit, pixels } from './fixtures/pixels';
import {
	BLUE,
	change,
	fill,
	GREEN,
	make,
	RED,
	removeMade,
	rowsOfEight,
	segmentsOn,
	share,
	start
} from './fixtures/shared-device';
import { m } from '../src/lib/paraglide/messages.js';

const isFullScreen = (page: Page) => page.evaluate(() => !!document.fullscreenElement);
const picture = (page: Page) => page.getByTestId('preview');
const enter = (page: Page) =>
	page.getByRole('button', { name: m.light_page_full_screen(), exact: true });
const leave = (page: Page) => page.getByRole('button', { name: m.full_screen_page_leave() });
const FULL = new RegExp(`#/full-screen/${PANEL}$`);
const LIGHT = new RegExp(`#/lights/${PANEL}$`);
/** The device of the light Panel. */
const PANEL_LEDS = 'dev_q4r6y1bj8d';
const linkOf = (device: string) => `/#/device-full-screen/${device}`;

/** How often the page was loaded from now on. */
function countLoads(page: Page) {
	let loads = 0;
	page.on('request', (request) => request.isNavigationRequest() && loads++);
	return () => loads;
}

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

for (const [what, address] of [
	['light', `/#/full-screen/${PANEL}`],
	['device', linkOf(PANEL_LEDS)]
] as const) {
	test(`in OBS: only the picture of a ${what}, without a click, also after LedFx was away`, async ({
		page
	}, testInfo) => {
		test.slow();
		await page.addInitScript(() => localStorage.setItem('ledfx-ui:previews-paused', 'true'));
		const loads = countLoads(page);
		const first = await startLedfx({ config: FIXTURE_CONFIG });
		const port = Number(new URL(first.url).port);
		await page.goto(first.url + address);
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

		// No light is on when it comes back: black, until one is.
		const config = JSON.parse(readFileSync(FIXTURE_CONFIG, 'utf8'));
		for (const light of config.virtuals) light.active = false;
		const dark = testInfo.outputPath('config.json');
		writeFileSync(dark, JSON.stringify(config));
		const third = await startLedfx({ config: dark, port });
		try {
			await expect(picture(page)).toBeHidden({ timeout: 20_000 });
			await expectNothingElse();
			await expect(page.getByRole('main')).toHaveCSS('background-color', 'rgb(0, 0, 0)');
			const light = `${third.url}/api/v2/virtuals/${PANEL}`;
			await page.request.patch(light, { data: { active: true } });
			await expect(picture(page)).toBeVisible();
			await expectAlive(page);
			await expectNothingElse();
			expect(loads()).toBe(1);
		} finally {
			await third.stop();
		}
	});
}

test.describe('of a device', () => {
	test.afterEach(({ request }) => removeMade(request));

	test('two links opened once follow whichever light is on', async ({ page, context, request }) => {
		const wall = (name: string) => share(request, { config: { name, pixel_count: 30 }, parts: [] });
		const left = await wall('Left wall');
		const right = await wall('Right wall');
		await fill(request, left.own, RED);
		await fill(request, right.own, GREEN);
		const both = await make(request, '/api/v2/virtuals', {
			config: { name: 'Both walls' },
			segments: [left, right].flatMap(({ device }) => segmentsOn(device, [[0, 29]]))
		});

		const other = await context.newPage();
		const loads = [page, other].map(countLoads);
		await page.goto(linkOf(left.device));
		await other.goto(new URL(linkOf(right.device), page.url()).href);
		const expectShown = async (onLeft: string, onRight: string) => {
			await expect.poll(() => colorsOf(picture(page))).toBe(onLeft.repeat(30));
			await expect.poll(() => colorsOf(picture(other))).toBe(onRight.repeat(30));
		};
		await expectShown('r', 'g');

		const halves = 'rgb(0,0,255) 0%, rgb(0,0,255) 50%, rgb(255,0,0) 50%, rgb(255,0,0) 100%';
		await start(request, both.id, 'gradient', { gradient: `linear-gradient(90deg, ${halves})` });
		await expectShown('b', 'r');

		// One of the walls alone, which turns off the light over both.
		await change(request, left.own, { active: true });
		await change(request, right.own, { active: true });
		await expectShown('r', 'g');
		expect(loads.map((count) => count())).toEqual([1, 1]);
	});

	test('its link is in the menu, for one light and for several', async ({ page, request }) => {
		const shared = await share(request, {
			config: { pixel_count: 30 },
			parts: [{ name: 'Sofa', leds: [[0, 9]], color: RED }]
		});
		for (const [device, name] of [
			[PANEL_LEDS, 'Panel'],
			[shared.device, 'Attic']
		] as const) {
			await page.goto('about:blank'); // takes the message about the last one away
			await page.goto(`/#/devices/${device}`);
			await choose(page, name, m.more_menu_copy_link());
			await expect(page.getByText(m.copy_button_done())).toBeVisible();
			expect(await pasted(page)).toBe(new URL(linkOf(device), page.url()).href);
		}
	});

	test('a matrix that is wired to and fro has each LED in its place', async ({ page, request }) => {
		const { device, own, ids } = await share(request, {
			config: { pixel_count: 64 },
			own: { rows: 8 },
			parts: [
				{ name: 'Clock', leds: rowsOfEight(0, 4, true), color: RED, config: { rows: 4 } },
				// The first two LEDs of the wire in the last row are at its right.
				{ name: 'Dot', leds: [[56, 57]], color: BLUE }
			]
		});
		await change(request, own, { segments: segmentsOn(device, rowsOfEight(0, 8, true)) });
		await page.goto(linkOf(device));
		const expectSquare = async () => {
			const { width, height } = (await picture(page).boundingBox())!;
			expect(height).toBe(await page.evaluate(() => innerHeight));
			expect(width).toBe(height);
		};
		const dark = '.'.repeat(8 * 3);
		await expect.poll(() => colorsOf(picture(page))).toBe('r'.repeat(32) + dark + '......bb');
		await expectSquare();

		// Its own light alone has all of it.
		for (const id of [ids.Clock, ids.Dot]) await request.delete(`/api/v2/virtuals/${id}`);
		await fill(request, own, GREEN);
		await expect.poll(() => colorsOf(picture(page))).toBe('g'.repeat(64));
		await expectSquare();
	});

	test('Escape and the button lead to the device', async ({ page }) => {
		const device = page.getByRole('heading', { name: 'Panel', level: 1 });
		await page.goto(linkOf(PANEL_LEDS));
		await expectAlive(page);
		await page.keyboard.press('Escape');
		await expect(page).toHaveURL(`/#/devices/${PANEL_LEDS}`);
		await expect(device).toBeFocused();

		await page.goto('about:blank');
		await page.goto(linkOf(PANEL_LEDS));
		await expectAlive(page);
		await page.mouse.move(100, 100); // shows the button
		await leave(page).click();
		await expect(page).toHaveURL(`/#/devices/${PANEL_LEDS}`);
		await expect(device).toBeVisible();
	});

	test('the picture on its page fills the screen as that of a light does', async ({
		page,
		request
	}) => {
		const { device, address, ids } = await share(request, {
			config: { pixel_count: 30 },
			parts: [{ name: 'Sofa', leds: [[0, 9]], color: RED }]
		});
		await page.goto(address);
		const fills = async () => {
			await expect(page).toHaveURL(linkOf(device));
			await expect.poll(() => isFullScreen(page)).toBe(true);
			await expect.poll(() => isLit(picture(page))).toBe(true);
		};
		await enter(page).click();
		await fills();
		await page.keyboard.press('Escape');
		await expect(page).toHaveURL(address);
		await expect.poll(() => isLit(picture(page))).toBe(true);
		await picture(page).dblclick();
		await fills();
		await picture(page).dblclick();
		await expect(page).toHaveURL(address);

		// Nothing to show: the button goes, and nothing moves.
		await expect(enter(page)).toBeVisible();
		const stage = page.locator('main div:has(> div > canvas[data-testid=preview])');
		const before = await stage.boundingBox();
		await change(request, ids.Sofa!, { active: false });
		await expect(enter(page)).toBeHidden();
		expect(await stage.boundingBox()).toEqual(before);
	});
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
