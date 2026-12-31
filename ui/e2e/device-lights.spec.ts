// Which light uses which LEDs, on the page of a device that several lights share.
import type { APIRequestContext, Locator, Page } from '@playwright/test';
import { faults } from './fixtures/faults';
import { expect, read, test } from './fixtures/ledfx';
import { wider } from './fixtures/pages';
import { pixels } from './fixtures/pixels';
import { m } from '../src/lib/paraglide/messages.js';

const RED = '#ff0000';
const GREEN = '#00ff00';
const BLUE = '#0000ff';

interface Part {
	name: string;
	/** From the first LED to the last, and whether they run backwards. */
	leds: [start: number, end: number, invert?: boolean][];
	color?: string;
	config?: object;
}

const made: string[] = [];
const segmentsOn = (device: string, leds: Part['leds']) =>
	leds.map(([start, end, invert = false]) => ({ device_id: device, start, end, invert }));

async function post(request: APIRequestContext, path: string, data: object) {
	const response = await request.post(path, { data });
	expect(response, await response.text()).toBeOK();
	return response.json();
}

/** A dummy device and lights on it, each in one color. One without a color stays off. */
async function share(
	request: APIRequestContext,
	{ config, parts, own }: { config: object; parts: Part[]; own?: object }
) {
	const device = await post(request, '/api/v2/devices', {
		type: 'dummy',
		config: { name: 'Attic', ...config }
	});
	made.push(device.id);
	if (own) {
		const changes = { config: own };
		expect(
			await request.patch(`/api/v2/virtuals/${device.own_virtual_id}`, { data: changes })
		).toBeOK();
	}
	const ids: Record<string, string> = { Attic: device.own_virtual_id };
	for (const { name, leds, color, config } of parts) {
		const light = await post(request, '/api/v2/virtuals', {
			config: { name, ...config },
			segments: segmentsOn(device.id, leds)
		});
		made.push(light.id);
		ids[name] = light.id;
		if (color) await fill(request, light.id, color);
	}
	return { device: device.id as string, ids, address: `/#/devices/${device.id}` };
}

const fill = async (request: APIRequestContext, light: string, color: string) =>
	expect(
		await request.put(`/api/v2/virtuals/${light}/effect`, {
			data: { type: 'single_color', config: { color } }
		})
	).toBeOK();

test.afterEach(async ({ request }) => {
	for (const id of made.splice(0).reverse()) {
		const kind = id.startsWith('dev_') ? 'devices' : 'virtuals';
		await request.delete(`/api/v2/${kind}/${id}`);
	}
});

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

/** The name of a link: a light that is on, and its LEDs. */
const has = (light: string, leds: string) =>
	expect.stringMatching(new RegExp(`^${light} .*${leds} ${m.light_chip_on()}$`));

/** What the preview shows: a letter for each LED, r, g, b or a dot for a dark one. */
async function shown(page: Page): Promise<string> {
	const leds = (await pixels(panel(page).getByTestId('preview'))).match(/\d+,\d+,\d+,\d+/g) ?? [];
	return leds
		.map((led) => led.split(',').map(Number))
		.map(([r = 0, g = 0, b = 0]) => (r > 99 ? 'r' : g > 99 ? 'g' : b > 99 ? 'b' : '.'))
		.join('');
}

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
	expect(await linkNames(panel(page))).toEqual([
		has('Sofa', '1–10'),
		has('Lamp', '11–20'),
		has('Shelf', '21–27')
	]);

	const strip = (await panel(page).getByTestId('preview').boundingBox())!;
	const lamp = (await panel(page).getByRole('link', { name: /^Lamp/ }).boundingBox())!;
	expect(Math.abs(lamp.x - strip.x - strip.width / 3)).toBeLessThan(2);
	expect(Math.abs(lamp.width - strip.width / 3)).toBeLessThan(4);
	expect(lamp.y).toBeGreaterThan(strip.y + strip.height);

	// It follows what LedFx tells, without being opened again.
	await request.patch(`/api/v2/virtuals/${ids.Lamp}`, { data: { active: false } });
	await expect(panel(page).getByRole('link', { name: /^Lamp/ })).toContainText(m.light_chip_off());
	await fill(request, ids.Attic!, GREEN);
	await expect(panel(page)).toContainText(m.device_lights_whole({ name: 'Attic', count: 30 }));
	await expect.poll(() => shown(page)).toBe('g'.repeat(30));
	expect((await linkNames(panel(page)))[0]).toEqual(has('Attic', '1–30'));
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
	/** Eight rows of eight. */
	const rows = (from: number, to: number, isZigzag = false): Part['leds'] =>
		Array.from({ length: to - from }, (_, i) => from + i).map((row) => [
			row * 8,
			row * 8 + 7,
			isZigzag && row % 2 === 1
		]);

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
	const { address, ids } = await share(request, { config: { pixel_count: 30 }, parts: [] });
	await fill(request, ids.Attic!, RED);
	await page.goto(address);
	await expect(
		page.getByRole('region', { name: m.shared_lights_on({ name: 'Attic' }) })
	).toBeVisible();
	await expect(panel(page)).toHaveCount(0);
	await expect(page.getByTestId('preview')).toHaveCount(0);
	// Also when a light over several devices has all of it.
	const [other] = await read(request, '/api/v2/devices');
	const segments = [made[0]!, other.id].flatMap((device) => segmentsOn(device, [[0, 29]]));
	made.push((await post(request, '/api/v2/virtuals', { config: { name: 'Room' }, segments })).id);
	await expect(page.getByRole('link', { name: `Room ${m.light_chip_off()}` })).toBeVisible();
	await expect(panel(page)).toHaveCount(0);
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
		for (const { address } of [strip, matrix]) {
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
