import type { APIRequestContext } from '@playwright/test';
import { startLedfx } from '../scripts/ledfx.ts';
import { DESK, expect, lights, PANEL, read, ROOM, SHELF, test } from './fixtures/ledfx';
import { isLit, pixels } from './fixtures/pixels';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts, quoted, typeName } from './fixtures/names';
import { goAway, noticesOf } from './fixtures/searches';

const effectOf = async (request: APIRequestContext, id: string) =>
	(await request.get(`/api/v2/virtuals/${id}`)).json().then((virtual) => virtual.effect);

test('the start page shows every light, live', async ({ page }) => {
	await page.goto('/');
	await expect(page.getByRole('article').getByRole('heading', { level: 2 })).toHaveText([
		'Desk',
		'Panel',
		'Shelf strip',
		'Whole room'
	]);
	const shelf = page.getByLabel(m.light_preview_label({ name: 'Shelf strip' }));
	await expect.poll(() => isLit(shelf)).toBe(true);
	const before = await pixels(shelf);
	await expect.poll(() => pixels(shelf)).not.toBe(before);
	await expect(page.getByLabel(m.light_preview_label({ name: 'Panel' }))).toHaveJSProperty(
		'height',
		16
	);
	await expect(page.locator('main')).not.toContainText(/(vrt|dev)_/);
});

test('an effect is found by what people call it, and says what it shows', async ({
	page,
	request
}) => {
	type Known = { kind: string; name: string; summary: string; search_words: string[] };
	const all: Known[] = await read(request, '/api/v2/schemas');
	const { name, summary, search_words } = all.find(
		(each) => each.kind === 'effect' && each.search_words.length > 0
	)!;
	await page.goto(`/#/lights/${DESK}`);
	const effects = page.getByRole('region', { name: m.shared_effects() });
	await effects.getByRole('searchbox').fill(search_words[0]!.toUpperCase());
	const tile = effects.getByRole('button', { name, exact: true });
	await expect(tile).toHaveAccessibleDescription(summary);
	await tile.click();
	await expect(page.getByRole('region', { name: m.light_page_settings() })).toContainText(summary);
	await request.delete(`/api/v2/virtuals/${DESK}/effect`);
});

test('an effect that somebody builds, renames or removes meanwhile', async ({ page, request }) => {
	await page.goto(`/#/lights/${DESK}`);
	const own = page.getByRole('region', { name: ledfxTexts.schemas_category_my_effects });
	await expect(
		page.getByRole('button', { name: typeName('effect', 'rainbow'), exact: true })
	).toBeVisible();
	await expect(own).toHaveCount(0);

	const effects = '/api/v2/effects';
	const [{ definition }] = await (await request.get('/api/v2/effect-recipes')).json();
	const made = await request.post(effects, { data: { name: 'Lagoon', definition } });
	const { id } = await made.json();
	await expect(own.getByRole('button', { name: 'Lagoon' })).toBeVisible();
	// Another client starts it: it has its name here, not its id.
	expect(await request.put(`/api/v2/virtuals/${DESK}/effect`, { data: { type: id } })).toBeOK();
	await expect(own.getByRole('button', { name: 'Lagoon' })).toHaveAttribute('aria-pressed', 'true');
	await expect(page.locator('main')).not.toContainText(id);

	await request.put(`${effects}/${id}`, { data: { name: 'Reef', definition } });
	await expect(own.getByRole('button', { name: 'Reef' })).toBeVisible();
	await request.delete(`/api/v2/virtuals/${DESK}/effect`);
	expect(await request.delete(`${effects}/${id}`)).toBeOK();
	await expect(own).toHaveCount(0);
});

test('asks LedFx for no more of a picture than shows, and only while it shows', async ({
	page
}) => {
	const sent: { type: string; id: number; virtual_id?: string; max_pixels?: number }[] = [];
	const addresses: string[] = [];
	page.on('websocket', (socket) => {
		addresses.push(new URL(socket.url()).pathname);
		socket.on('framesent', ({ payload }) => sent.push(JSON.parse(String(payload))));
	});
	const asked = (light: string) =>
		sent.filter((each) => each.type === 'subscribe_virtual_preview' && each.virtual_id === light);

	await page.setViewportSize({ width: 390, height: 800 });
	await page.goto(`/#/lights/${SHELF}`);
	const shelf = page.getByLabel(m.light_preview_label({ name: 'Shelf strip' }));
	await expect.poll(() => isLit(shelf)).toBe(true);
	expect(asked(SHELF)).toHaveLength(1);
	expect(asked(SHELF)[0]!.max_pixels).toBeLessThanOrEqual(1024);

	await page.setViewportSize({ width: 1400, height: 800 });
	await expect.poll(() => asked(SHELF).length).toBe(2);
	expect(asked(SHELF)[1]!.max_pixels).toBeGreaterThan(asked(SHELF)[0]!.max_pixels!);
	const closed = (id: number) => sent.some((each) => each.type === 'close' && each.id === id);
	expect(closed(asked(SHELF)[0]!.id)).toBe(true);

	await page.getByRole('button', { name: m.app_shell_pause_previews() }).click();
	await expect.poll(() => closed(asked(SHELF)[1]!.id)).toBe(true);
	// One connection for everything.
	expect(addresses).toEqual(['/api/v2/websocket']);
});

for (const goesDark of [true, false]) {
	const shown = goesDark ? 'is black, as the light is' : 'has the last picture of the light';
	test(`a preview that is opened while LedFx is paused ${shown}`, async ({ page, request }) => {
		const setDark = (on: boolean) =>
			request.patch('/api/v2/config', { data: { flush_on_deactivate: on } });
		expect(await setDark(goesDark)).toBeOK();
		await request.patch('/api/v2/system', { data: { sending_paused: true } });
		try {
			await page.goto(`/#/lights/${SHELF}`);
			const picture = page.getByTestId('preview');
			await expect(picture).toBeVisible(); // once it has a picture
			await expect.poll(() => isLit(picture)).toBe(!goesDark);
		} finally {
			await request.patch('/api/v2/system', { data: { sending_paused: false } });
			await setDark(true);
		}
		await expect
			.poll(() => isLit(page.getByLabel(m.light_preview_label({ name: 'Shelf strip' }))))
			.toBe(true);
		await expect(page.getByTestId('preview').locator('..').locator('..')).not.toContainText(
			m.light_preview_ledfx_paused()
		);
	});
}

test('open a light, choose an effect, change a setting, see it live', async ({ page, request }) => {
	await page.goto('/');
	await page.getByRole('link', { name: 'Desk' }).click();
	await expect(page).toHaveURL(new RegExp(`#/lights/${DESK}$`));
	await expect(page.getByText(m.light_page_no_effect())).toBeVisible();

	await page.getByRole('searchbox', { name: m.effect_picker_search() }).fill('rainb');
	await page.getByRole('button', { name: typeName('effect', 'rainbow'), exact: true }).click();
	const settings = page.getByRole('region', { name: m.light_page_settings() });
	await expect(
		settings.getByRole('heading', { name: typeName('effect', 'rainbow') })
	).toBeVisible();
	await expect(
		page.getByRole('button', { name: typeName('effect', 'rainbow'), exact: true })
	).toHaveAttribute('aria-pressed', 'true');
	await expect.poll(() => isLit(page.getByTestId('preview'))).toBe(true);

	const speed = settings.locator('[data-field="speed"]').getByRole('slider');
	await speed.focus();
	await speed.press('End');
	const max = Number(await speed.getAttribute('aria-valuemax'));
	await expect.poll(async () => (await effectOf(request, DESK)).config.speed).toBe(max);

	await settings
		.getByRole('button', { name: m.field_row_reset({ label: ledfxTexts.schemas_speed_title }) })
		.click();
	await expect.poll(async () => (await effectOf(request, DESK)).config.speed).not.toBe(max);
	await expect(
		settings.getByRole('button', {
			name: m.field_row_reset({ label: ledfxTexts.schemas_speed_title })
		})
	).toBeHidden();
});

test('an effect for a matrix says so on a light with one row, and leads to where its LEDs are placed', async ({
	page,
	request
}) => {
	const before = [];
	for (const light of [SHELF, PANEL]) before.push(await effectOf(request, light));
	const [shelf, panel] = before.map(({ type, config }) => ({ type, config }));
	const hint = page
		.getByRole('region', { name: m.light_page_settings() })
		.locator('a[href*="#/light-layout/"]');
	for (const light of [SHELF, PANEL]) {
		await request.put(`/api/v2/virtuals/${light}/effect`, { data: { type: 'plasma2d' } });
	}
	await page.goto(`/#/lights/${PANEL}`); // it has 16 rows
	await expect(page.getByRole('heading', { name: typeName('effect', 'plasma2d') })).toBeVisible();
	await expect(hint).toBeHidden();
	await page.goto(`/#/lights/${SHELF}`);
	await expect(hint).toBeVisible();
	await hint.click();
	await expect(page).toHaveURL(new RegExp(`#/light-layout/${SHELF}$`));
	await expect(page.getByRole('form', { name: m.shared_led_places() })).toBeVisible();

	// An effect for any light says nothing of it.
	await request.put(`/api/v2/virtuals/${SHELF}/effect`, { data: shelf });
	await page.goto(`/#/lights/${SHELF}`);
	await expect(page.getByRole('region', { name: m.shared_presets() })).toBeVisible();
	await expect(hint).toBeHidden();
	await request.put(`/api/v2/virtuals/${PANEL}/effect`, { data: panel });
});

test('a light without an effect leads to where its LEDs are placed, also on a phone', async ({
	page,
	request
}) => {
	const add = async (name: string, config: object) =>
		(
			await request.post('/api/v2/devices', {
				data: { type: 'dummy', config: { name, ...config } }
			})
		).json();
	const [strip, bulb] = [
		await add('New strip', { pixel_count: 60 }),
		await add('New bulb', { pixel_count: 1 })
	];
	const lightOf = async ({ id }: { id: string }) =>
		(await lights(request)).find(({ device_id }) => device_id === id)!.id;
	const main = page.getByRole('main');
	const way = main.getByRole('link', { name: m.place_leds_go() });
	const next = main.getByRole('link', { name: m.light_page_own_effect() });
	const open = async (id: string) => {
		await page.goto('about:blank');
		await page.goto(`/#/lights/${id}`);
		await expect(next).toBeVisible();
	};
	const light = await lightOf(strip);
	for (const width of [390, 1280]) {
		await page.setViewportSize({ width, height: 800 });
		await request.delete(`/api/v2/virtuals/${light}/effect`);
		await open(light);
		await expect(way).toBeInViewport();
		await way.click();
		await expect(page).toHaveURL(new RegExp(`#/light-layout/${light}$`));

		// The effects stay under the finger when one of them starts. On the next visit the line is gone.
		await open(light);
		const before = await next.boundingBox();
		await request.put(`/api/v2/virtuals/${light}/effect`, { data: { type: 'rainbow' } });
		await expect(way).toBeHidden();
		expect(await next.boundingBox()).toEqual(before);
		await open(light);
		await expect(way).toBeHidden();
	}

	// It has its rows already, though no effect. And there is nothing to place on a bulb.
	await request.delete(`/api/v2/virtuals/${light}/effect`);
	await request.patch(`/api/v2/virtuals/${light}`, { data: { config: { rows: 6 } } });
	for (const id of [light, await lightOf(bulb)]) {
		await open(id);
		await expect(way).toBeHidden();
	}
	for (const { id } of [strip, bulb]) await request.delete(`/api/v2/devices/${id}`);
});

test('a value LedFx refuses goes back, with the reason beside it', async ({ page, request }) => {
	await page.goto(`/#/lights/${SHELF}`);
	const before = (await effectOf(request, SHELF)).config.speed;
	const speed = page.locator('[data-field="speed"]').getByRole('spinbutton');
	await speed.fill('9999');
	await speed.press('Enter');
	await expect(page.locator('[data-field=speed]').getByRole('alert')).toBeVisible();
	await expect(speed).toHaveValue(String(before));
	expect((await effectOf(request, SHELF)).config.speed).toBe(before);
});

test('a change that comes too late leaves the other effect alone', async ({ page, request }) => {
	const effect = `/api/v2/virtuals/${SHELF}/effect`;
	const before = await effectOf(request, SHELF);
	await page.goto(`/#/lights/${SHELF}`);
	const speed = page.locator('[data-field="speed"]').getByRole('spinbutton');
	await expect(speed).toBeVisible();
	// Another effect starts while the change is on its way.
	await page.route(`**${effect}`, async (route) => {
		if (route.request().method() === 'PATCH') {
			await request.put(effect, { data: { type: 'energy' } });
		}
		await route.continue();
	});
	const answer = page.waitForResponse(
		(got) => got.url().endsWith(effect) && got.request().method() === 'PATCH'
	);
	await speed.fill('3');
	await speed.press('Enter');
	expect((await answer).ok()).toBe(false);
	const said = m.effect_settings_not_made({ light: 'Shelf strip', effect: 'Energy' });
	await expect(page.getByText(said)).toBeVisible();
	expect((await effectOf(request, SHELF)).type).toBe('energy');
	await request.put(effect, { data: { type: before.type, config: before.config } });
});

test('a change from elsewhere shows without a reload', async ({ page, request }) => {
	await page.goto(`/#/lights/${PANEL}`);
	const settings = page.getByRole('region', { name: m.light_page_settings() });
	await expect(settings.getByRole('heading', { level: 2 })).toHaveText(
		typeName('effect', 'plasma2d')
	);
	await request.put(`/api/v2/virtuals/${PANEL}/effect`, { data: { type: 'rainbow' } });
	await expect(settings.getByRole('heading', { level: 2 })).toHaveText(
		typeName('effect', 'rainbow')
	);
	await request.put(`/api/v2/virtuals/${PANEL}/effect`, { data: { type: 'plasma2d' } });
});

test('two open pages show a change, and read only the light that changed', async ({
	page,
	context,
	request
}) => {
	const light = `/api/v2/virtuals/${SHELF}`;
	const { name } = await read(request, light);
	const rename = (name: string) => request.patch(light, { data: { config: { name } } });
	const other = await context.newPage();
	await noticesOf(other);
	const asked = new Set<string>();
	for (const each of [page, other]) {
		await each.goto('/#/');
		await expect(each.getByRole('heading', { name })).toBeVisible();
		await each.waitForLoadState('networkidle');
		each.on('request', (one) => asked.add(new URL(one.url()).pathname));
	}

	await rename('Bookcase');
	for (const each of [page, other])
		await expect(each.getByRole('heading', { name: 'Bookcase' })).toBeVisible();
	expect([...asked]).toEqual([light]);

	// What changes while a page is away was announced to nobody there.
	const comeBack = await goAway(other);
	await rename('Cupboard');
	await expect(page.getByRole('heading', { name: 'Cupboard' })).toBeVisible();
	comeBack();
	await expect(other.getByRole('heading', { name: 'Cupboard' })).toBeVisible({ timeout: 15_000 });
	await rename(name);
});

test('a light turns off and on, and keeps its effect', async ({ page, request }) => {
	await page.goto('/');
	const toggle = page.getByRole('switch', { name: 'Shelf strip' });
	await toggle.click();
	await expect(toggle).not.toBeChecked();
	const virtual = async () => (await request.get(`/api/v2/virtuals/${SHELF}`)).json();
	await expect.poll(async () => (await virtual()).active).toBe(false);
	await toggle.click();
	await expect(toggle).toBeChecked();
	await expect.poll(async () => (await virtual()).active).toBe(true);
	expect((await virtual()).effect.type).toBe('rainbow');
	// Nothing to turn on: it has never had an effect.
	await expect(page.getByRole('switch', { name: 'Whole room' })).toBeDisabled();
});

test('copy an effect to other lights, with its settings', async ({ page, request }) => {
	const copied = await effectOf(request, SHELF);
	await page.goto(`/#/lights/${SHELF}`);
	await page.getByRole('button', { name: m.effect_settings_copy_to() }).click();
	const dialog = page.getByRole('dialog');
	await expect(dialog.getByRole('checkbox')).toHaveCount(3);
	await expect(dialog.getByRole('button', { name: m.action_copy() })).toBeDisabled();
	await dialog.getByRole('checkbox', { name: 'Desk' }).check();
	await dialog.getByRole('checkbox', { name: 'Whole room' }).check();
	await dialog.getByRole('button', { name: m.action_copy() }).click();
	await expect(
		page.getByText(m.copy_effect_done({ names: quoted('Desk', 'Whole room') }))
	).toBeVisible();
	expect(await effectOf(request, DESK)).toEqual(copied);

	// The whole room took the pixels of the others.
	for (const id of [DESK, ROOM]) {
		expect((await request.delete(`/api/v2/virtuals/${id}/effect`)).ok()).toBe(true);
		await request.patch(`/api/v2/virtuals/${id}`, { data: { active: false } });
	}
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: true } });
});

test('an effect that measures itself shows its frame rate', async ({ page }) => {
	await page.goto(`/#/lights/${PANEL}`);
	const settings = page.getByRole('region', { name: m.light_page_settings() });
	await settings.getByRole('button', { name: m.schema_form_advanced() }).click();
	await settings.locator('[data-field="diag"]').getByRole('switch').click();
	const rate = page.getByLabel(m.frame_rate_label(), { exact: true });
	await expect(rate.getByRole('definition').nth(0)).toContainText(/[1-9]/);
	await expect(rate.getByRole('definition').nth(1)).toContainText(/\d+\.\d/);
	await settings.locator('[data-field="diag"]').getByRole('switch').click();
	await expect(settings.locator('[data-field="diag"]').getByRole('switch')).not.toBeChecked();
});

test('devices link to the lights on them', async ({ page }) => {
	await page.goto('/#/devices');
	await expect(page.getByRole('heading', { level: 2 })).toHaveText([
		'Desk',
		'Panel',
		'Shelf strip'
	]);
	await page
		.getByRole('list', { name: m.shared_lights_on({ name: 'Desk' }) })
		.getByRole('link', { name: 'Whole room' })
		.click();
	await expect(page).toHaveURL(new RegExp(`#/lights/${ROOM}$`));
	await expect(
		page.getByText(m.light_page_pixels_on({ count: 168, devices: 'Shelf strip, Desk' }))
	).toBeVisible();
});

test('an address that leads nowhere says so', async ({ page }) => {
	await page.goto('/#/lights/shelf-strip');
	await expect(page.getByRole('heading', { name: m.not_found_title() })).toBeVisible();
});

test('it says when LedFx is gone, and carries on when it is back', async ({ page }) => {
	test.setTimeout(90_000);
	const first = await startLedfx();
	await page.goto(first.url);
	await expect(page.getByRole('heading', { name: 'Desk' })).toBeVisible();
	await first.stop();
	await expect(page.getByText(m.shared_connection_lost())).toBeVisible();
	const second = await startLedfx({ port: first.port });
	await expect(page.getByText(m.shared_connection_lost())).toBeHidden({ timeout: 20_000 });
	await expect
		.poll(() => isLit(page.getByLabel(m.light_preview_label({ name: 'Shelf strip' }))))
		.toBe(true);
	await second.stop();
});

test('says when silence has changed the lights', async ({ page, request }) => {
	// Real silence takes a sound input and a wait, so LedFx's answer is changed on its way.
	let letGo = false;
	let state = 'normal';
	await page.route('**/api/v2/system', async (route) => {
		const system = await (await route.fetch()).json();
		Object.assign(system.silence_scene, { lights_let_go: letGo, state });
		await route.fulfill({ json: system });
	});
	await page.goto('/#/');
	const line = page.getByText(m.lights_let_go());
	await expect(page.getByRole('link', { name: 'Shelf strip' }).first()).toBeVisible();
	await expect(line).toBeHidden();

	// A change of anything about LedFx makes the page read it again, as silence does.
	letGo = true;
	await request.patch('/api/v2/system', { data: { lights_off: true } });
	await page.reload(); // it waits for the next visit, and moves nothing
	await expect(line).toBeVisible();
	letGo = false;
	await request.patch('/api/v2/system', { data: { lights_off: false } });
	await expect(line).toBeHidden();

	state = 'silence_active';
	await request.patch('/api/v2/system', { data: { lights_off: true } });
	await expect(page.getByText(m.lights_silence())).toBeVisible();
	state = 'normal';
	await request.patch('/api/v2/system', { data: { lights_off: false } });
	await expect(page.getByText(m.lights_silence())).toBeHidden();
	await page.unrouteAll({ behavior: 'wait' });
});
