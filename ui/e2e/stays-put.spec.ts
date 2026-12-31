// What comes or goes by itself moves nothing that somebody may be about to press.
import type { APIRequestContext, Page } from '@playwright/test';
import type { components } from '../src/lib/api/generated/v2';
import { breaksOff } from './fixtures/connection';
import { choose, expect, PANEL, read, SHELF, test } from './fixtures/ledfx';
import { online } from './fixtures/online';
import { everyPage } from './fixtures/pages';
import { addScene, removeScene } from './fixtures/scenes';
import { answerFound, foundEntry, measureToo, noticesOf } from './fixtures/searches';
import {
	change,
	eightStrips,
	fill,
	make,
	RED,
	removeMade,
	segmentsOn,
	share
} from './fixtures/shared-device';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts } from './fixtures/names';

type Schemas = components['schemas'];

test.afterEach(({ request }) => removeMade(request));

const NO_SOUND = 'The sound card is gone.';
const TROUBLE = {
	code: null,
	message: null,
	reason: 'It doesn’t answer.',
	since: '2026-12-28T12:00:00Z'
};
const TRACK = {
	title: 'Steady Beat',
	artist: 'Test Bed',
	album: 'Generated',
	song_id: null,
	url: null,
	position_ms: 1000,
	duration_ms: 90_000,
	is_playing: true
};

/** What LedFx says of itself once everything happens at once, by where it is read and what tells of it. */
async function everything(request: APIRequestContext) {
	const [playlist] = await read(request, '/api/v2/playlists');
	const scene = playlist.items[0].scene_id;
	return [
		[
			'system',
			'system',
			(now: Schemas['SystemInfo']) => ({ ...now, lights_off: true, restart_required: true })
		],
		[
			'audio/devices',
			'audio_device',
			(now: Schemas['AudioDevices']) => ({
				...now,
				state: 'failed',
				reason: NO_SOUND,
				message: null
			})
		],
		[
			'devices',
			'device',
			(now: object[]) => now.map((device) => ({ ...device, online: false, trouble: TROUBLE }))
		],
		[
			'integrations',
			'integration',
			(now: object[]) =>
				now.map((each) => ({ ...each, active: true, status: 'failed', trouble: TROUBLE }))
		],
		[
			'playlist-player',
			'playlist_player',
			(now: Schemas['PlaylistPlayer']) => ({
				...now,
				playlist_id: playlist.id,
				scene_id: scene,
				scene_ids: [scene],
				position: 0,
				duration_ms: 30_000,
				remaining_ms: 20_000,
				paused: true
			})
		],
		[
			'now-playing',
			'now_playing',
			(now: Schemas['NowPlaying']) => ({ ...now, source: 'mpris', track: TRACK })
		]
	] as const;
}

const PRESSED = ['a', 'button', 'input', '[role=button]', '[role=slider]', '[tabindex="0"]']
	.flatMap((each) => [`nav ${each}`, `main ${each}`])
	.join();

/** Keeps where everything is that can be pressed. */
const keepPlaces = (page: Page) =>
	page.evaluate((selector) => {
		const nameOf = (each: HTMLElement) =>
			(each.getAttribute('aria-label') || each.innerText || each.id).trim();
		const all = () =>
			[...document.querySelectorAll<HTMLElement>(selector)].filter((each) =>
				each.checkVisibility({ visibilityProperty: true })
			);
		const places = all().map((each) => [each, nameOf(each), each.getBoundingClientRect()] as const);
		Object.assign(window, { places, nameOf, all });
	}, PRESSED);

/**
 * What is no longer there, and by how many pixels to the right and down it moved. What holds on to the
 * bottom goes down when the screen is so much higher.
 */
const moved = (page: Page, higher = 0) =>
	page.evaluate(async (higher) => {
		for (let i = 0; i < 2; i++) await new Promise(requestAnimationFrame);
		const { places, nameOf, all } = window as unknown as {
			places: [HTMLElement, string, DOMRect][];
			nameOf: (each: HTMLElement) => string;
			all: () => HTMLElement[];
		};
		const here = all();
		const old = new Set(places.map(([each]) => each));
		return places.flatMap(([each, name, was]) => {
			// Another one can have taken its place, with the same name.
			const same = here.filter((other) => !old.has(other) && nameOf(other) === name);
			const now = here.includes(each) ? each : same.length === 1 ? same[0] : undefined;
			if (!now) return [];
			const { x, y } = now.getBoundingClientRect();
			const by = [x - was.x, y - was.y].map(Math.round);
			return by.some(Boolean) && !(higher && by[0] === 0 && by[1] === higher)
				? [`${name.slice(0, 40)}: ${by}`]
				: [];
		});
	}, higher);

/** The page's own mark, and not a line of LedFx's log that has the word in it. */
const loading = (page: Page) =>
	page.getByRole('main').getByText(m.shared_loading(), { exact: true });

for (const width of [1280, 390, 320]) {
	test(`nothing moves by itself on a page of ${width} pixels`, async ({ page, request }) => {
		test.setTimeout(6 * test.info().timeout);
		await page.setViewportSize({ width, height: 800 });
		const pages = await everyPage(request);
		const news = await everything(request);
		let isBusy = false;
		for (const [path, , change] of news) {
			await page.route(`**/api/v2/${path}`, async (route) => {
				if (route.request().method() !== 'GET') return route.fallback();
				const response = await route.fetch();
				const json = await response.json();
				// The computer of a test has no sound, which its LedFx says at once.
				const calm = path === 'audio/devices' ? { ...json, state: 'idle', reason: null } : json;
				await route.fulfill({ json: isBusy ? change(json as never) : calm });
			});
		}
		const tell = await noticesOf(page);
		const find = await answerFound(page, {});
		measureToo(page, () => (isBusy ? { fps: 22, render_ms_average: 40 } : {}));
		/** LedFx says that all of it changed, and the page has read it. */
		const turn = async (busy: boolean) => {
			// It shows some of them only once it has read these two as well.
			const paths = ['found-devices', 'virtuals', 'playlists', ...news.map(([path]) => path)];
			const reads = paths.map((path) =>
				page.waitForResponse((response) => response.url().endsWith(`/api/v2/${path}`))
			);
			isBusy = busy;
			for (const [, resource] of news) tell(resource, null);
			find({
				items: busy ? ['Attic', 'Cellar'].map((key) => foundEntry({ key, type: 'wled' })) : []
			});
			await Promise.all(reads);
			const isSaid = page.getByText(NO_SOUND).first();
			// The page with nothing but the pixels says nothing.
			if (!page.url().includes('full-screen/')) await expect(isSaid).toBeVisible({ visible: busy });
		};

		for (const address of pages.addresses) {
			await page.goto('about:blank');
			await page.goto(address);
			await expect(page.getByRole('heading', { level: 1 }).first()).toBeAttached();
			await expect(loading(page)).toHaveCount(0);
			await keepPlaces(page);
			await turn(true);
			if (address === `/#/lights/${PANEL}`) {
				// The numbers have to say it for some seconds.
				const slow = page.getByText(m.frame_rate_advice_effect());
				await expect(slow).toBeVisible({ timeout: 15_000 });
			}
			expect.soft(await moved(page), `${address}, once it comes`).toEqual([]);

			// Now it is in its place, which it keeps when it goes.
			await page.reload();
			await expect(page.getByRole('heading', { level: 1 }).first()).toBeAttached();
			await expect(loading(page)).toHaveCount(0);
			await keepPlaces(page);
			await turn(false);
			expect.soft(await moved(page), `${address}, once it goes`).toEqual([]);
			// As when a phone hides the bar with the address.
			await page.setViewportSize({ width, height: 860 });
			expect.soft(await moved(page, 60), `${address}, on a higher screen`).toEqual([]);
			await page.setViewportSize({ width, height: 800 });
		}
		await pages.clear();
	});
}

for (const width of [1280, 390, 320]) {
	test(`nothing moves on a page of ${width} pixels when a preset can be updated`, async ({
		page,
		request
	}) => {
		await page.setViewportSize({ width, height: 800 });
		const effect = `/api/v2/virtuals/${PANEL}/effect`;
		const { type, config } = await read(request, effect);
		await request.put(effect, { data: { type: 'rainbow', config: { speed: 6 } } });
		const all = '/api/v2/effects/rainbow/presets';
		const name = 'The long evening with everybody in the garden';
		const { id } = await (await request.post(all, { data: { name, config: { speed: 6 } } })).json();
		await page.goto(`/#/lights/${PANEL}`);
		if (width < 1024)
			await page.getByRole('button', { name: m.light_page_settings(), exact: true }).click();
		const presets = page.getByRole('region', { name: m.shared_presets() });
		await expect(presets.getByRole('button', { name, exact: true })).toHaveAttribute(
			'aria-pressed',
			'true'
		);
		// The handles of the sliders find their place just after they show.
		const isMoving = async () => {
			await keepPlaces(page);
			return await moved(page);
		};
		await expect.poll(isMoving).toEqual([]);
		await request.patch(effect, { data: { config: { speed: 8 } } });
		const update = presets.getByRole('button', { name: m.action_update_name({ name }) });
		await expect(update).toBeVisible();
		// The handle of the slider shows the new speed.
		const others = async () =>
			(await moved(page)).filter((each) => !each.startsWith(ledfxTexts.schemas_speed_title));
		expect(await others()).toEqual([]);
		const [own, save, row] = await Promise.all(
			[update, presets.getByRole('button', { name: m.preset_picker_save_as() }), presets].map(
				(each) => each.boundingBox()
			)
		);
		expect(own!.x).toBeGreaterThanOrEqual(row!.x);
		expect(own!.x + own!.width).toBeLessThanOrEqual(save!.x);
		expect(save!.x + save!.width).toBeLessThanOrEqual(row!.x + row!.width);

		// Or the click scrolls, as on a phone the bar at the bottom lies over it.
		await update.evaluate((each) => each.scrollIntoView({ block: 'center' }));
		await keepPlaces(page);
		await update.click();
		await expect(update).toBeHidden();
		expect(await others()).toEqual([]);
		await request.delete(`${all}/${id}`);
		await request.put(effect, { data: { type, config } });
	});
}

for (const width of [1280, 390, 320]) {
	test(`nothing moves on a device’s page of ${width} pixels when a light goes on or off`, async ({
		page,
		request
	}) => {
		test.setTimeout(3 * test.info().timeout);
		await page.setViewportSize({ width, height: 800 });
		const long = 'The strip behind the curtain at the back';
		const { strips, stage } = await eightStrips(request, { strip: long, big: `${long}, all` });
		const strip = strips[0]!;

		// Three lights on a part each, two of them on the same LEDs, and one that has all of it.
		const parts = await share(request, {
			config: { name: 'Shelf', pixel_count: 60 },
			parts: [
				{ name: 'Left', leds: [[0, 29]] },
				{ name: 'Middle', leds: [[20, 39]] },
				{ name: 'All of the shelf', leds: [[0, 59]] }
			]
		});
		// A light beside the rows of a matrix, and one that has to be below it.
		const matrix = await share(request, {
			config: { name: 'Window', pixel_count: 64 },
			own: { rows: 8 },
			parts: [
				{ name: 'Upper half', leds: [[0, 31]] },
				{ name: 'Corner', leds: [[32, 33]] }
			]
		});
		const [other] = await read(request, '/api/v2/devices');
		const room = await make(request, '/api/v2/virtuals', {
			config: { name: 'Room' },
			segments: [...segmentsOn(other.id, [[0, 9]]), ...segmentsOn(matrix.device, [[0, 63]])]
		});

		for (const { address, lights } of [
			{ address: strip.address, lights: [stage, strip.own] },
			{ address: parts.address, lights: Object.values(parts.ids) },
			{ address: matrix.address, lights: [...Object.values(matrix.ids), room.id] }
		]) {
			// The page opens with all of them off, with the first and with the second, and goes on to each.
			for (const atFirst of [undefined, ...lights.slice(0, 2)]) {
				const turnOff = async () => {
					for (const light of lights) await change(request, light, { active: false });
				};
				await turnOff();
				if (atFirst) await fill(request, atFirst, RED);
				await page.goto('about:blank');
				await page.goto(address);
				const panel = page.getByRole('region', { name: m.device_lights_which() });
				const on = panel.getByRole('button', { name: m.light_page_full_screen() });
				await expect(on).toBeVisible({ visible: !!atFirst });
				await expect(loading(page)).toHaveCount(0);
				await keepPlaces(page);
				for (const next of [...lights, undefined]) {
					await turnOff();
					await expect(on).toBeHidden();
					if (next) await fill(request, next, RED);
					if (next) await expect(on).toBeVisible();
					expect.soft(await moved(page), `${address}, ${atFirst} → ${next}`).toEqual([]);
				}
			}
		}
	});
}

test('nothing moves on a phone when an integration connects, or loses its connection', async ({
	page,
	request
}) => {
	await page.setViewportSize({ width: 390, height: 800 });
	let status = 'connecting';
	await page.route('**/api/v2/integrations', async (route) => {
		if (route.request().method() !== 'GET') return route.fallback();
		const response = await route.fetch();
		const all: object[] = await response.json();
		await route.fulfill({ json: all.map((each) => ({ ...each, active: true, status })) });
	});
	const tell = await noticesOf(page);
	for (const type of ['mqtt_hass', 'qlc']) {
		const made = await request.post('/api/v2/integrations', {
			data: { type, config: { name: type, ip_address: '127.0.0.1' }, active: false }
		});
		const address = `/integrations/${(await made.json()).id}`;
		status = 'connecting';
		await page.goto(`/#${address}`);
		await expect(page.getByText(m.integration_status_connecting(), { exact: true })).toBeVisible();
		await expect(loading(page)).toHaveCount(0);
		await keepPlaces(page);
		for (const [next, word] of [
			['connected', m.integration_status_connected()],
			['connecting', m.integration_status_connecting()]
		] as const) {
			status = next;
			tell('integration', null);
			await expect(page.getByText(word, { exact: true })).toBeVisible();
			expect.soft(await moved(page), `${type}, ${next}`).toEqual([]);
		}
		await request.delete(`/api/v2${address}`);
	}
});

test('no setting moves when LedFx is back, and none still says that it doesn’t answer', async ({
	page,
	request
}) => {
	const effect = `/api/v2/virtuals/${SHELF}/effect`;
	const { type, config } = await read(request, effect);
	await request.put(effect, { data: { type: 'rainbow' } });
	const breakOff = await breaksOff(page);
	await page.goto(`/#/lights/${SHELF}`);
	const sliders = page.getByRole('region', { name: m.light_page_settings() }).getByRole('slider');
	await expect(sliders.first()).toBeVisible();

	await page.route('**/api/v2/**', (route) => route.abort());
	await sliders.first().press('ArrowRight');
	const noAnswer = page.getByText(m.errors_no_answer());
	await expect(noAnswer).toBeVisible();
	const places = () =>
		sliders.evaluateAll((all) => all.map((each) => each.getBoundingClientRect().y));
	const before = await places();
	expect(before.length).toBeGreaterThan(1);
	await page.unroute('**/api/v2/**');
	await breakOff();
	await expect(noAnswer).toBeHidden();
	expect(await places()).toEqual(before);
	await request.put(effect, { data: { type, config } });
});

test('a gradient that LedFx didn’t take can be changed again without losing hold of it', async ({
	page,
	request
}) => {
	const data = {
		name: 'Tide',
		value: 'linear-gradient(90deg, #ff0000 0%, #00ff00 50%, #0000ff 100%)'
	};
	const tide = await (await request.post('/api/v2/gradients', { data })).json();
	const breakOff = await breaksOff(page);
	await page.goto('/#/colors');
	await page.getByRole('button', { name: 'Tide', exact: true }).click();
	const middle = page.getByRole('dialog').getByRole('slider').nth(1);
	await page.route('**/api/v2/gradients/**', (route) => route.abort());
	await middle.press('ArrowRight');
	const noAnswer = page.getByText(m.errors_no_answer());
	await expect(noAnswer).toBeVisible();
	await expect(middle).toHaveValue('50');

	await page.unroute('**/api/v2/gradients/**');
	await breakOff();
	await expect(noAnswer).toBeHidden();
	await middle.press('ArrowRight');
	await page.keyboard.press('ArrowRight');
	await expect(middle).toHaveValue('52');
	await expect(middle).toBeFocused();
	await expect
		.poll(async () => (await read(request, `/api/v2/gradients/${tide.id}`)).value)
		.toContain('52%');
	await request.delete(`/api/v2/gradients/${tide.id}`);
});

test('the example of a crash report is as high before LedFx is back', async ({ page, request }) => {
	await online(page, request);
	const breakOff = await breaksOff(page);
	await page.goto('/#/');
	await page.route('**/crash-report-example', (route) => route.abort());
	await page.getByRole('region').getByRole('button', { expanded: false }).first().click();
	const dialog = page.getByRole('dialog');
	await expect(dialog.getByText(m.errors_no_answer())).toBeVisible();
	const place = await dialog.boundingBox();
	await page.unroute('**/crash-report-example');
	await breakOff();
	await expect(dialog.getByRole('region', { name: m.crash_report_example_report() })).toBeVisible();
	expect(await dialog.boundingBox()).toEqual(place);
});

test('no dialog moves when LedFx is back, and none still says that it doesn’t answer', async ({
	page,
	request
}) => {
	const breakOff = await breaksOff(page);
	const scene = await addScene(request, 'Morning', SHELF, 'rain');
	const noAnswer = page.getByRole('dialog').getByText(m.errors_no_answer());

	/** Presses the button while LedFx is gone. */
	const isStill = async (name: string) => {
		const button = page.getByRole('dialog').getByRole('button', { name, exact: true });
		await page.route('**/api/v2/**', (route) => route.abort());
		await button.click();
		await expect(noAnswer).toBeVisible();
		const place = await button.boundingBox();
		await page.unroute('**/api/v2/**');
		await breakOff();
		await expect(noAnswer).toBeHidden();
		expect(await button.boundingBox(), name).toEqual(place);
		await expect(button).toBeEnabled();
		await page.keyboard.press('Escape');
		await expect(page.getByRole('dialog')).toBeHidden();
	};

	await page.goto('/#/scenes');
	await page.getByRole('button', { name: m.shared_save_scene() }).click();
	await page.getByRole('dialog').getByRole('textbox', { name: m.shared_name() }).fill('Evening');
	await isStill(m.action_save());

	await choose(page, 'Morning', m.action_remove_more());
	await isStill(m.action_remove());
	await removeScene(request, scene);
});
