import { join } from 'node:path';
import { chooseInput, playBeat } from '../scripts/sound.ts';
import { expect, read, test } from './fixtures/ledfx';
import { online } from './fixtures/online';
import { answerFound, foundEntry } from './fixtures/searches';
import { m } from '../src/lib/paraglide/messages.js';
import { typeName } from './fixtures/names';

test.use({ config: join(import.meta.dirname, 'fixtures/empty-config.json') });

test('closed first steps stay closed, and a new LedFx says what needs a light', async ({
	page
}) => {
	await page.goto('/#/');
	const steps = page.getByRole('region', { name: m.first_steps_title() });
	await expect(steps).toBeVisible();
	await expect(page.getByRole('heading', { name: m.lights_none() })).toBeHidden();
	await steps.getByRole('button', { name: m.first_steps_close() }).click();
	await expect(steps).toBeHidden();
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
	await page.reload();
	await expect(page.getByRole('heading', { name: m.lights_none() })).toBeVisible();
	await expect(steps).toBeHidden();

	await page.getByRole('link', { name: m.page_explore() }).click();
	await expect(page.getByRole('heading', { name: m.features_effects() })).toBeVisible();
	await expect(page.getByRole('link', { name: m.features_effects(), exact: true })).toBeHidden();
	await expect(page.getByText(m.explore_page_needs_light())).toBeVisible();
	await page.getByRole('link', { name: m.page_add_device() }).click();
	await expect(page.getByRole('heading', { name: m.page_add_device(), level: 1 })).toBeVisible();
});

test('an empty Devices page lists what is found while it is open, and nothing moves', async ({
	page
}) => {
	const change = await answerFound(page, {});
	await page.goto('/#/devices');
	const found = page.getByRole('region', { name: m.found_list_title() });
	await expect(found).toBeVisible();
	const places = () =>
		Promise.all(
			[
				page.getByRole('link', { name: m.page_add_device() }),
				found.getByRole('button', { name: m.find_panel_search_again() }),
				page.getByRole('heading', { name: m.devices_page_empty() })
			].map((each) => each.boundingBox())
		);
	const before = await places();

	const entry = { type: 'hue', kind: 'hub', next_step: 'pair', address: '192.0.2.12' } as const;
	const bridges = ['Attic', 'Hall'].map((name) => foundEntry({ ...entry, key: name, name }));
	for (const count of [1, 2]) {
		change({ items: bridges.slice(0, count) });
		await expect(found.getByRole('listitem')).toHaveCount(count);
		expect(await places()).toEqual(before);
	}
	await expect(found.getByRole('button', { name: `${m.found_list_set_up()} Hall` })).toBeVisible();
});

test('the questions come before the first steps', async ({ page, request }) => {
	await online(page, request);
	await page.goto('/#/');
	await expect(page.getByRole('main').getByRole('heading')).toHaveText([
		m.page_lights(),
		m.first_questions_title({ count: 2 }),
		m.first_steps_title()
	]);
});

test('an answer in another browser moves no step', async ({ page, request }) => {
	await online(page, request);
	await page.goto('/#/');
	const questions = page.getByRole('region', { name: m.first_questions_title({ count: 2 }) });
	const steps = page.getByRole('region', { name: m.first_steps_title() });
	await expect(questions).toBeVisible();
	const before = await steps.boundingBox();
	const answered = { check_for_updates: false, crash_reports: false };
	await request.patch('/api/v2/config', { data: answered });
	await expect(questions).toBeHidden();
	expect(await steps.boundingBox()).toEqual(before);
	const none = { check_for_updates: null, crash_reports: null };
	await request.patch('/api/v2/config', { data: none });
});

test('without a sound input the steps go on, and once done they stay away', async ({
	page,
	request
}) => {
	const added = { type: 'dummy', config: { name: 'Shelf', pixel_count: 30 } };
	const device = await (await request.post('/api/v2/devices', { data: added })).json();
	await page.goto('/#/');
	const steps = page.getByRole('region', { name: m.first_steps_title() });
	await expect(steps.getByRole('link', { name: m.first_steps_sound_action() })).toBeVisible();
	await expect(steps.getByRole('button', { name: m.first_steps_scene_action() })).toBeHidden();
	await steps.getByRole('link', { name: m.first_steps_effect_action() }).click();
	await page.getByRole('button', { name: typeName('effect', 'rainbow') }).click();
	await expect(page.getByRole('region', { name: m.shared_presets() })).toBeVisible();
	await page.getByRole('navigation').getByRole('link', { name: m.page_lights() }).click();
	await steps.getByRole('button', { name: m.first_steps_scene_action() }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('textbox', { name: m.shared_name() }).fill('Evening');
	await dialog.getByRole('button', { name: m.action_save() }).click();
	await expect(steps).toBeHidden();

	const [scene] = await read(request, '/api/v2/scenes');
	await request.delete(`/api/v2/scenes/${scene.id}`);
	await request.delete(`/api/v2/devices/${device.id}`);
	await expect(page.getByRole('heading', { name: m.lights_none() })).toBeVisible();
	await expect(steps).toBeHidden();
});

test('the first steps tick themselves off as they are done', async ({ page, ledfx }) => {
	await page.goto('/#/');
	const steps = page.getByRole('region', { name: m.first_steps_title() });
	const items = steps.getByRole('listitem');
	const done = (count: number) =>
		expect(items.filter({ hasText: m.first_steps_done() })).toHaveCount(count);
	const back = () =>
		page.getByRole('navigation').getByRole('link', { name: m.page_lights() }).click();
	await expect(items).toHaveCount(4);
	await done(0);
	await steps.locator('a[href$="#/explore"]').click();
	await expect(page.getByRole('heading', { name: m.page_explore(), level: 1 })).toBeVisible();
	await back();

	await steps.getByRole('link', { name: m.page_add_device() }).click();
	await page.getByRole('link', { name: typeName('device', 'dummy') }).click();
	await page.locator('[data-field="name"]').getByRole('textbox').fill('Shelf');
	await page.locator('[data-field="pixel_count"]').getByRole('spinbutton').fill('30');
	await page.getByRole('button', { name: m.action_add(), exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Shelf', level: 1 })).toBeVisible();
	await back();
	await done(0); // it has no LEDs, and the other steps can go on

	// LedFx hears nothing without a sound card: a browser's sound is one.
	const beat = await playBeat(ledfx.url, 'Kitchen radio');
	await steps.getByRole('link', { name: m.first_steps_sound_action() }).click();
	// LedFx sends no notice about a browser's sound that starts, so the page reads again.
	await page.reload();
	await page.getByRole('radio', { name: /Kitchen radio/ }).check();
	await back();
	await done(1);

	await steps.getByRole('link', { name: m.first_steps_effect_action() }).click();
	await page.getByRole('button', { name: typeName('effect', 'rainbow') }).click();
	await expect(page.getByRole('region', { name: m.shared_presets() })).toBeVisible();
	await back();
	await done(2);

	await steps.getByRole('button', { name: m.first_steps_scene_action() }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('textbox', { name: m.shared_name() }).fill('Evening');
	await dialog.getByRole('button', { name: m.action_save() }).click();
	await expect(steps).toBeHidden();
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
	beat.stop();
});

test('a light on the screen shows what LedFx does, before there are any LEDs', async ({
	page,
	request,
	ledfx
}) => {
	for (const { id } of await read(request, '/api/v2/devices')) {
		await request.delete(`/api/v2/devices/${id}`); // from the tests before
	}
	await page.goto('/#/');
	const tryIt = page.getByRole('button', { name: m.on_screen_try() });
	await tryIt.click();
	await expect(page.getByRole('heading', { name: m.on_screen_name(), level: 1 })).toBeVisible();
	const preview = page.getByLabel(m.light_preview_label({ name: m.on_screen_name() }));
	await expect(preview).toBeVisible();
	const [light] = await read(request, '/api/v2/virtuals');
	expect(light.effect.type).toBe('rainbow'); // it moves without sound
	const sound = page.getByRole('main').getByRole('status');
	await expect(sound.getByRole('link')).toHaveAttribute('href', /#\/audio$/); // it hears none yet

	// With sound, the page says that LedFx hears it.
	const beat = await playBeat(ledfx.url, 'Kitchen radio');
	await chooseInput(ledfx.url, 'Kitchen radio');
	await expect(sound.getByText(m.on_screen_idle())).toBeVisible();
	await page
		.getByRole('button', { name: typeName('effect', 'energy') })
		.first()
		.click();
	await expect(sound.getByText(m.on_screen_hears())).toBeVisible();

	// Real ones are the next step, and it goes as easily as it came.
	await expect(
		page.getByRole('main').getByRole('link', { name: m.page_add_device() })
	).toBeVisible();
	await page.getByRole('button', { name: m.action_remove(), exact: true }).click();
	await page.getByRole('dialog').getByRole('button', { name: m.action_remove() }).click();
	await expect(tryIt).toBeVisible();
	expect(await read(request, '/api/v2/devices')).toEqual([]);

	// Now that LedFx has sound, it starts with an effect that follows it.
	await tryIt.click();
	await expect(page.getByRole('heading', { name: m.on_screen_name(), level: 1 })).toBeVisible();
	const [next] = await read(request, '/api/v2/virtuals');
	expect(next.effect.type).toBe('energy');
	const [device] = await read(request, '/api/v2/devices');
	await request.delete(`/api/v2/devices/${device.id}`);
	beat.stop();
});
