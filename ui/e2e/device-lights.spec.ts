// Which light uses which LEDs, on the page of a device that several lights share.
import type { Locator, Page } from '@playwright/test';
import { faults } from './fixtures/faults';
import { expect, read, test } from './fixtures/ledfx';
import { wider } from './fixtures/pages';
import { colorsOf } from './fixtures/pixels';
import {
	BLUE,
	change,
	eightStrips,
	fill,
	GREEN,
	make,
	RED,
	removeMade,
	rowsOfEight as rows,
	segmentsOn,
	share,
	type Part
} from './fixtures/shared-device';
import { m } from '../src/lib/paraglide/messages.js';

test.afterEach(({ request }) => removeMade(request));

const panel = (page: Page) => page.getByRole('region', { name: m.device_lights_which() });
/** Without the word joiners that keep a range on one line. */
const textOf = async (what: Locator) =>
	(await what.innerText()).replaceAll('\u2060', '').replace(/\s+/g, ' ').trim();
const linkNames = (within: Locator) =>
	within
		.getByRole('list')
		.getByRole('link')
		.evaluateAll((links) =>
			links.map((link) => link.textContent!.replaceAll('\u2060', '').replace(/\s+/g, ' ').trim())
		);

/** What a link says after the name of a light that is on: which LEDs it has. */
const has = (count: number, ranges: string) =>
	expect.stringContaining(`${m.device_lights_leds({ count, ranges })} ${m.light_chip_on()}`);

const shown = (page: Page) => colorsOf(panel(page).getByTestId('preview'));

const THREE: Part[] = [
	{ name: 'Sofa', leds: [[0, 9]], color: RED },
	{ name: 'Lamp', leds: [[10, 19]], color: GREEN },
	{ name: 'Shelf', leds: [[20, 26]], color: BLUE }
];

test('a strip shows what all its lights show, and each light below its LEDs', async ({
	page,
	request
}) => {
	const { address, ids } = await share(request, { config: { pixel_count: 30 }, parts: THREE });
	await page.goto(address);
	await expect(panel(page).getByRole('link')).toHaveCount(4);
	expect(await textOf(panel(page))).toContain('28–30');
	await expect
		.poll(() => shown(page))
		.toBe('r'.repeat(10) + 'g'.repeat(10) + 'b'.repeat(7) + '...');
	const names = await linkNames(panel(page));
	expect(names.map((name) => name.split(' ')[0])).toEqual(['Sofa', 'Lamp', 'Shelf']);
	expect(names).toEqual([has(10, '1–10'), has(10, '11–20'), has(7, '21–27')]);

	const strip = (await panel(page).getByTestId('preview').boundingBox())!;
	const lamp = (await panel(page).getByRole('link', { name: /^Lamp/ }).boundingBox())!;
	expect(Math.abs(lamp.x - strip.x - strip.width / 3)).toBeLessThan(2);
	expect(Math.abs(lamp.width - strip.width / 3)).toBeLessThan(4);
	expect(lamp.y).toBeGreaterThan(strip.y + strip.height);

	// It follows what LedFx tells, without being opened again.
	await request.patch(`/api/v2/virtuals/${ids.Lamp}`, { data: { active: false } });
	await expect(panel(page).getByRole('link', { name: /^Lamp/ })).toContainText(m.light_chip_off());
	await fill(request, ids.Attic!, GREEN);
	const isOn = m.device_lights_whole({ name: 'Attic', count: 30, others: 3 });
	await expect(panel(page)).toContainText(isOn);
	await expect.poll(() => shown(page)).toBe('g'.repeat(30));
	// Its place among the others is there with the next visit: nothing moves by itself.
	const attic = { name: 'Attic', count: 30 };
	await expect(panel(page)).toContainText(m.device_lights_all_leds_on(attic));
	await page.reload();
	await expect(panel(page)).toContainText(isOn);
	const [first] = await linkNames(panel(page));
	expect(first).toMatch(/^Attic /);
	expect(first).toEqual(has(30, '1–30'));
});

test('the keyboard reaches each light once, and the light of the whole device', async ({
	page,
	request
}) => {
	const { address, ids } = await share(request, { config: { pixel_count: 30 }, parts: THREE });
	for (const width of [1280, 320]) {
		await page.setViewportSize({ width, height: 800 });
		await page.goto(address);
		const links = panel(page).getByRole('link');
		await expect(links).toHaveCount(4);
		await links.first().focus();
		for (const name of ['Sofa', 'Lamp', 'Shelf', 'Attic']) {
			await expect(page.locator(':focus')).toHaveAttribute('href', `#/lights/${ids[name]}`);
			await page.keyboard.press('Tab');
		}
	}
	await expect(panel(page)).toContainText(m.device_lights_all_leds({ name: 'Attic', count: 30 }));
	await panel(page).getByRole('link', { name: /^Lamp/ }).focus();
	await page.keyboard.press('Enter');
	await expect(page.getByRole('heading', { name: 'Lamp', level: 1 })).toBeVisible();
});

test('two lights on the same LEDs lie below each other, and the page says what that means', async ({
	page,
	request
}) => {
	const parts: Part[] = [
		{ name: 'Mirror', leds: [[0, 19]], color: RED },
		{ name: 'Coats', leds: [[15, 29]] }
	];
	const { address } = await share(request, { config: { pixel_count: 30 }, parts });
	await page.goto(address);
	await expect
		.poll(() => textOf(panel(page)))
		.toContain(m.device_lights_clash_leds({ first: 'Mirror', second: 'Coats', ranges: '16–20' }));
	const chips = [/^Mirror/, /^Coats/].map((name) => panel(page).getByRole('link', { name }));
	await expect(chips[0]!).toContainText(m.light_chip_on());
	await expect(chips[1]!).toContainText(m.light_chip_off());
	const [mirror, coats] = await Promise.all(chips.map((chip) => chip.boundingBox()));
	expect(coats!.y).toBeGreaterThanOrEqual(mirror!.y + mirror!.height);
	expect(coats!.x).toBeLessThan(mirror!.x + mirror!.width);
});

test.describe('a matrix', () => {
	test('has its lights beside their rows, and is put right when it is wired to and fro', async ({
		page,
		request
	}) => {
		const { address, ids, device } = await share(request, {
			config: { pixel_count: 64 },
			own: { rows: 8 },
			parts: [
				{ name: 'Clock', leds: rows(0, 4, true), color: RED, config: { rows: 4 } },
				// The first two LEDs of the wire in the last row are at its right.
				{ name: 'Dot', leds: [[56, 57]], color: BLUE }
			]
		});
		const data = { segments: segmentsOn(device, rows(0, 8, true)) };
		expect(await request.patch(`/api/v2/virtuals/${ids.Attic}`, { data })).toBeOK();
		await page.goto(address);
		const dark = '.'.repeat(8);
		await expect.poll(() => shown(page)).toBe('r'.repeat(32) + dark.repeat(3) + '......bb');

		// A light that isn't whole rows has no place beside them: then all are below.
		const items = panel(page).getByRole('listitem');
		await expect(items).toHaveCount(2);
		expect(await textOf(items.nth(0))).toMatch(/^Clock .*1–4$/);
		expect(await textOf(items.nth(1))).toMatch(/^Dot .*8.*7–8$/);

		await request.delete(`/api/v2/virtuals/${ids.Dot}`);
		await expect(panel(page).getByRole('link', { name: /^Clock/ })).toContainText('1');
		const picture = (await panel(page).getByTestId('preview').boundingBox())!;
		const clock = (await panel(page)
			.getByRole('link', { name: /^Clock/ })
			.boundingBox())!;
		expect(clock.x).toBeGreaterThan(picture.x + picture.width);
		expect(Math.abs(clock.y - picture.y)).toBeLessThan(2);
		expect(Math.abs(clock.height - picture.height / 2)).toBeLessThan(4);
	});
});

test('a matrix with a cut corner has a light beside every row, and shows its last LED', async ({
	page,
	request
}) => {
	// Three rows of three, without an LED at the top left: LedFx's eight don't fill the rows.
	const { address, ids, device } = await share(request, {
		config: { pixel_count: 8 },
		parts: [
			{ name: 'Top', leds: [[0, 1]], color: RED },
			{ name: 'Middle', leds: [[2, 4]], color: GREEN },
			{ name: 'Bottom', leds: [[5, 7]], color: BLUE }
		]
	});
	const gap = { device_id: 'gap', start: 0, end: 0, invert: false };
	const data = { config: { rows: 3 }, segments: [gap, ...segmentsOn(device, [[0, 7]])] };
	expect(await request.patch(`/api/v2/virtuals/${ids.Attic}`, { data })).toBeOK();
	await page.goto(address);
	await expect.poll(() => shown(page)).toBe('.rr' + 'ggg' + 'bbb');
	const picture = (await panel(page).getByTestId('preview').boundingBox())!;
	for (const [i, name] of ['Top', 'Middle', 'Bottom'].entries()) {
		const link = panel(page).getByRole('link', { name: new RegExp(`^${name}`) });
		await expect(link).toContainText(`${i + 1}`);
		const box = (await link.boundingBox())!;
		expect(Math.abs(box.y - picture.y - (i * picture.height) / 3)).toBeLessThan(2);
	}
});

test('a matrix is a strip once its own light says nothing about all of its LEDs', async ({
	page,
	request
}) => {
	const { address, ids, device } = await share(request, {
		config: { pixel_count: 32 },
		own: { rows: 4 },
		parts: [{ name: 'Clock', leds: [[0, 7]], color: RED }]
	});
	const all = 'r'.repeat(8) + '.'.repeat(24);
	const [other] = await read(request, '/api/v2/devices');
	for (const segments of [segmentsOn(device, [[0, 15]]), segmentsOn(other.id, [[0, 31]])]) {
		const own = `/api/v2/virtuals/${ids.Attic}`;
		expect(await request.patch(own, { data: { segments } })).toBeOK();
		await page.goto('/#/about');
		await page.goto(address);
		await expect.poll(() => shown(page)).toBe(all);
		await expect(panel(page).getByRole('link', { name: /^Clock/ })).toBeVisible();
		const { width, height } = (await panel(page).getByTestId('preview').boundingBox())!;
		expect(width).toBeGreaterThan(10 * height);
	}
});

test('a device that begins at another LED still shows each light above its name', async ({
	page,
	request
}) => {
	const config = { pixel_count: 30, center_offset: 7 };
	const { address } = await share(request, { config, parts: THREE });
	await page.goto(address);
	await expect
		.poll(() => shown(page))
		.toBe('r'.repeat(10) + 'g'.repeat(10) + 'b'.repeat(7) + '...');
});

test('a device with a light for itself only stays as it was', async ({ page, request }) => {
	const { address, ids, device } = await share(request, {
		config: { pixel_count: 30 },
		parts: []
	});
	await fill(request, ids.Attic!, RED);
	await page.goto(address);
	await expect(
		page.getByRole('region', { name: m.shared_lights_on({ name: 'Attic' }) })
	).toBeVisible();
	await expect(panel(page)).toHaveCount(0);
	await expect(page.getByTestId('preview')).toHaveCount(0);
	// Until another light uses it, also one that has all of it.
	await make(request, '/api/v2/virtuals', {
		config: { name: 'Room' },
		segments: segmentsOn(device, [[0, 29]])
	});
	await expect(panel(page)).toBeVisible();
});

test.describe('one light over eight strips that have a light each', () => {
	const rowOne = (columns: string) =>
		m.device_lights_block({ rows: '1', rowCount: 1, columns, columnCount: 50 });

	test('each strip shows what is on it, and which part of the big light it is', async ({
		page,
		request
	}) => {
		const { strips, stage } = await eightStrips(request);
		const [first, second] = [strips[0]!, strips[1]!];
		await fill(request, stage, RED);
		for (const [strip, columns] of [
			[first, '1–50'],
			[second, '51–100']
		] as const) {
			await page.goto(strip.address);
			await expect.poll(() => shown(page)).toBe('r'.repeat(50));
			await expect.poll(() => textOf(panel(page))).toContain(rowOne(columns));
		}
		await expect(panel(page).getByRole('link', { name: /^Stage/ })).toContainText(
			m.light_chip_on()
		);

		// The strip's own light takes over, and the big one goes off.
		await fill(request, second.own, GREEN);
		await expect.poll(() => shown(page)).toBe('g'.repeat(50));
		await expect(panel(page).getByRole('link', { name: /^Stage/ })).toContainText(
			m.light_chip_off()
		);
		await expect.poll(() => textOf(panel(page))).toContain(rowOne('51–100'));

		await change(request, second.own, { active: false });
		await expect(panel(page).getByTestId('preview')).toBeHidden();

		await panel(page)
			.getByRole('link')
			.and(page.locator(`[href="#/light-layout/${stage}"]`))
			.click();
		await expect(
			page.getByRole('heading', { name: m.shared_led_places(), level: 1 })
		).toBeVisible();
	});

	test('a strip that shows the same as the others is no part of it', async ({ page, request }) => {
		const { strips, stage } = await eightStrips(request);
		await page.goto(strips[1]!.address);
		const toLayout = panel(page).locator(`[href="#/light-layout/${stage}"]`);
		await expect(toLayout).toBeVisible();
		await change(request, stage, { config: { mapping: 'copy' } });
		await expect(toLayout).toHaveCount(0);
		await expect(panel(page).getByRole('link', { name: /^Stage/ })).toBeVisible();
	});

	test('the keyboard reaches the light, where its LEDs are, and the strip’s own light', async ({
		page,
		request
	}) => {
		const { strips, stage } = await eightStrips(request);
		const [{ own, address }] = strips as [(typeof strips)[0]];
		for (const width of [1280, 320]) {
			await page.setViewportSize({ width, height: 800 });
			await page.goto(address);
			await expect(panel(page).getByRole('link')).toHaveCount(3);
			await panel(page).getByRole('link').first().focus();
			for (const to of [`lights/${stage}`, `light-layout/${stage}`, `lights/${own}`]) {
				await expect(page.locator(':focus')).toHaveAttribute('href', `#/${to}`);
				await page.keyboard.press('Tab');
			}
		}
	});
});

for (const colorScheme of ['dark', 'light'] as const) {
	test(`fits any screen and can be read, ${colorScheme}`, async ({ page, request }) => {
		await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
		const long = 'The shelf behind the television '.repeat(2) + 'x'.repeat(40);
		const strip = await share(request, {
			config: { pixel_count: 300 },
			parts: [
				{ name: 'Tiny', leds: [[0, 0]] },
				{ name: long, leds: [[1, 99]], color: RED },
				{
					name: 'Twice',
					leds: [
						[90, 140],
						[200, 220]
					]
				}
			]
		});
		const matrix = await share(request, {
			config: { name: 'Window', pixel_count: 256 },
			own: { rows: 16 },
			parts: [
				{ name: `${long} 2`, leds: [[0, 127]], color: RED },
				{ name: 'Lower', leds: [[128, 255]] }
			]
		});
		const { strips } = await eightStrips(request, { strip: `${long} no.`, big: `${long} all` });
		for (const { address } of [strip, matrix, strips[7]!]) {
			for (const width of [320, 390, 1280]) {
				await page.setViewportSize({ width, height: 800 });
				await page.goto(address);
				await expect(panel(page)).toBeVisible();
				expect.soft(await wider(page), `${address} at ${width}`).toBeLessThanOrEqual(0);
				expect.soft(await faults(page), `${address} at ${width}`).toEqual([]);
			}
		}
	});
}
