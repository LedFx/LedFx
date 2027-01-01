import type { APIRequestContext } from '@playwright/test';
import { chooseInput, playBeat } from '../scripts/sound.ts';
import { DESK, expect, read, ROOM, SHELF, test } from './fixtures/ledfx';
import { addScene, removeScene } from './fixtures/scenes';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts, typeName } from './fixtures/names';

/** What LedFx has in a section of its config. */
const sectionOf = async (request: APIRequestContext, section: string) =>
	(await read(request, '/api/config'))[section];

test('choose an input, see that LedFx hears it, set what counts as silence', async ({
	page,
	request,
	ledfx
}) => {
	const beat = await playBeat(ledfx.url, 'Kitchen radio');
	await page.goto('/#/');
	await page.getByRole('link', { name: m.page_audio() }).click();
	const status = page.getByRole('region', { name: m.audio_hears() }).getByRole('status');
	await expect(page.getByText(m.app_shell_no_hearing({ reason: '' }).trim())).toBeVisible();
	await page.getByRole('radio', { name: 'Kitchen radio' }).check();
	await expect(page.getByRole('radio', { name: 'Kitchen radio' })).toBeChecked();
	await request.put(`/api/v2/virtuals/${DESK}/effect`, { data: { type: 'energy' } });
	await expect(status).toContainText(m.spectrum_sound());
	const part = page.getByRole('group', { name: m.song_part_label() });
	await expect(part.locator('[aria-current]')).toHaveCount(1);

	// How loud it is, and the mark at the setting, which moves with it.
	const level = page.getByTestId('sound-level');
	const [loud, mark] = [level.locator('div'), level.locator('span')];
	await expect.poll(async () => (await loud.boundingBox())!.width).toBeGreaterThan(50);
	const minimum = page.locator('[data-field="min_volume"]').getByRole('spinbutton');
	await minimum.fill('100');
	await minimum.press('Enter');
	await expect(mark).toHaveAttribute('style', /left: 100%/);
	await expect(status).toContainText(m.spectrum_silence());
	// The words stay, so that the slider doesn't move away under the mouse.
	await expect(part.locator('[aria-current]')).toHaveCount(0);
	await expect(part.getByRole('listitem')).toHaveCount(4);
	await expect(loud).toHaveClass(/bg-input/);
	await minimum.fill('20');
	await minimum.press('Enter');
	await expect(status).toContainText(m.spectrum_sound());

	await minimum.fill('700');
	await minimum.press('Enter');
	await expect(page.locator('[data-field=min_volume]').getByRole('alert')).toBeVisible();
	beat.stop();
	// The tests of a worker share one LedFx, and others start with a light that shows nothing.
	await request.delete(`/api/v2/virtuals/${DESK}/effect`);
});

test('the beat is found with beatnn, and somebody can go back to the older way', async ({
	page,
	request
}) => {
	const stored = async () =>
		((await sectionOf(request, 'audio')) as { tempo_method: string }).tempo_method;
	await request.patch('/api/v2/config', { data: { audio: { tempo_method: 'beatnn' } } });
	await page.goto('/#/audio');
	await page.getByRole('button', { name: m.schema_form_advanced() }).first().click();
	const method = page.locator('[data-field="tempo_method"]').getByRole('combobox');
	await expect(method).toHaveText(ledfxTexts.schemas_tempo_method_choice_beatnn);
	await method.click();
	await page.getByRole('option', { name: ledfxTexts.schemas_tempo_method_choice_default }).click();
	await expect.poll(stored).toBe('default');
	await page
		.getByRole('button', {
			name: m.field_row_reset({ label: ledfxTexts.schemas_tempo_method_title })
		})
		.click();
	await expect.poll(stored).toBe('beatnn');
	await expect(method).toHaveText(ledfxTexts.schemas_tempo_method_choice_beatnn);
});

test('it says why the beat is found in another way than chosen, and that no input is wrong', async ({
	page
}) => {
	const why = 'This computer is too slow.';
	await page.route('**/api/v2/audio/devices', async (route) => {
		const answer = await route.fetch();
		await route.fulfill({ json: { ...(await answer.json()), beat_reason: why } });
	});
	await page.goto('/#/audio');
	await expect(page.getByRole('region', { name: m.audio_hears() })).toContainText(why);
	await expect(page.getByRole('region', { name: m.audio_input() })).not.toContainText(why);
});

test('a scene starts when the sound stops, and goes when it is back', async ({
	page,
	request,
	ledfx
}) => {
	const scene = await addScene(request, 'Quiet', DESK, 'single_color');
	const beat = await playBeat(ledfx.url, 'Kitchen radio');
	await chooseInput(ledfx.url, 'Kitchen radio');
	await request.put(`/api/v2/virtuals/${DESK}/effect`, { data: { type: 'energy' } });

	await page.goto('/#/audio');
	const silence = page.getByRole('region', { name: m.audio_silence() });
	const stored = async () => (await read(request, '/api/v2/config')).silence_scene;
	const what = silence.locator('[data-field="action"]').getByRole('combobox').first();
	await what.click();
	await page.getByRole('option', { name: ledfxTexts.schemas_action_choice_let_go }).click();
	await expect.poll(async () => (await stored()).action).toEqual({ type: 'let_go' });
	await what.click();
	await page.getByRole('option', { name: ledfxTexts.schemas_action_choice_scene }).click();
	await expect(silence).toContainText(m.variant_control_unsent());
	expect((await stored()).action).toEqual({ type: 'let_go' });
	await silence.locator('[data-field="scene_id"]').getByRole('combobox').click();
	await page.getByRole('option', { name: 'Quiet' }).click();
	await expect(silence).not.toContainText(m.variant_control_unsent());
	const seconds = silence.locator('[data-field="timeout_s"]').getByRole('spinbutton');
	await seconds.fill('0.5');
	await seconds.press('Enter');
	await silence.locator('[data-field="enabled"]').getByRole('switch').click();
	await expect
		.poll(stored)
		.toEqual({ enabled: true, action: { type: 'scene', scene_id: scene }, timeout_s: 0.5 });

	const patience = { timeout: 15_000 };
	const desk = page.getByRole('article').filter({ hasText: 'Desk' });
	const setMinimum = (min_volume: number) =>
		request.put('/api/config', { data: { audio: { min_volume } } });
	await page.goto('/#/');
	await expect(desk).toContainText(typeName('effect', 'energy'));
	await setMinimum(1);
	await expect(desk).toContainText(typeName('effect', 'single_color'), {
		...patience,
		ignoreCase: true
	});
	await setMinimum(0.2);
	await expect(desk).toContainText(typeName('effect', 'energy'), patience);

	await page.request.patch('/api/v2/config', {
		data: { silence_scene: { action: { type: 'dark' } } }
	});
	await setMinimum(1);
	await expect(desk.getByRole('switch')).not.toBeChecked(patience);
	await setMinimum(0.2);
	await expect(desk.getByRole('switch')).toBeChecked(patience);
	await expect(desk).toContainText(typeName('effect', 'energy'));

	beat.stop();
	await request.put('/api/config', { data: { silence_scene: { enabled: false } } });
	await removeScene(request, scene);
	await request.delete(`/api/v2/virtuals/${DESK}/effect`);
});

test('one press makes a soft warm light for when the sound stops', async ({ page, request }) => {
	await page.goto('/#/audio');
	const make = page.getByRole('button', { name: m.warm_silence_make() });
	// The scene is made, and can't be set: the next press takes it instead of making another.
	let refused = false;
	await page.route('**/api/v2/config', (route) => {
		if (refused || route.request().method() !== 'PATCH') return route.fallback();
		refused = true;
		return route.fulfill({ status: 500, json: {} });
	});
	// Nor does the page get the list with it, so that it doesn’t know of the scene.
	let missed = false;
	await page.route('**/api/v2/scenes', async (route) => {
		if (route.request().method() === 'POST') {
			await route.continue();
			missed = true;
		} else if (missed && !refused) await route.fulfill({ status: 500, json: {} });
		else await route.continue();
	});
	await make.click();
	await expect(page.getByText(m.warm_silence_failed())).toBeVisible();
	await expect(make).toBeEnabled();
	await make.click();
	await expect(page.getByText(m.warm_silence_done())).toBeVisible();
	await expect(make).toBeHidden();
	const { enabled, action } = (await read(request, '/api/v2/config')).silence_scene;
	expect(enabled).toBe(true);
	const scenes: { id: string; name: string; virtuals: { virtual_id: string }[] }[] = await read(
		request,
		'/api/v2/scenes'
	);
	const warm = scenes.filter(({ name }) => name.startsWith(m.warm_silence_name()));
	expect(warm).toHaveLength(1);
	const { id, virtuals } = warm[0]!;
	expect(action).toEqual({ type: 'scene', scene_id: id });
	expect(virtuals.map(({ virtual_id }) => virtual_id)).not.toContain(ROOM); // it shares their LEDs
	const silence = page.getByRole('region', { name: m.audio_silence() });
	await expect(silence.locator('[data-field="scene_id"]').getByRole('combobox')).toContainText(
		m.warm_silence_name()
	);
	// Switched off, the scene stays chosen, and nothing offers to replace it.
	await silence.getByRole('switch').click();
	await expect.poll(async () => (await sectionOf(request, 'silence_scene')).enabled).toBe(false);
	await expect(make).toBeHidden();
	await removeScene(request, id);
	await expect(make).toBeVisible();
	await request.patch('/api/v2/config', { data: { silence_scene: { action: { type: 'dark' } } } });
});

test('a scene that somebody chooses while the warm light is made stays', async ({
	page,
	request
}) => {
	const scene = await addScene(request, 'Quiet', DESK, 'single_color');
	const before = (await read(request, '/api/v2/scenes')).length;
	await page.goto('/#/audio');
	const make = page.getByRole('button', { name: m.warm_silence_make() });
	const what = page
		.getByRole('region', { name: m.audio_silence() })
		.locator('[data-field="scene_id"]')
		.getByRole('combobox');
	await page.route('**/api/v2/scenes', async (route) => {
		if (route.request().method() !== 'POST') return route.fallback();
		const action = { type: 'scene', scene_id: scene };
		const data = { silence_scene: { enabled: true, action } };
		expect(await request.patch('/api/v2/config', { data })).toBeOK();
		await expect(what).toContainText('Quiet');
		await route.continue();
	});
	const made = page.waitForResponse(
		(response) => response.url().endsWith('/api/v2/scenes') && response.status() === 201
	);
	await make.click();
	await made;
	await expect(page.getByText(m.warm_silence_chosen())).toBeVisible();
	// The warm light is there now, and goes again.
	await expect.poll(async () => (await read(request, '/api/v2/scenes')).length).toBe(before);
	await expect(what).toContainText('Quiet');
	await removeScene(request, scene);
	await request.patch('/api/v2/config', { data: { silence_scene: { action: { type: 'dark' } } } });
	await request.delete(`/api/v2/virtuals/${DESK}/effect`);
});

test('change how the sound is split', async ({ page, request }) => {
	await page.goto('/#/audio');
	const form = page.getByRole('region', { name: m.audio_bands() });
	const highest = form.locator('[data-field="max_frequencies"]').getByRole('textbox');
	await expect(highest).toHaveValue('350, 2000, 15000');
	await highest.fill('400 2000, 12000');
	await highest.press('Enter');
	const frequencies = async () => (await sectionOf(request, 'melbanks')).max_frequencies;
	await expect.poll(frequencies).toEqual([400, 2000, 12000]);
	await highest.fill('400, high');
	await highest.press('Enter');
	await expect(form.getByRole('alert')).toBeVisible();
	await expect(highest).toHaveValue('400, 2000, 12000');
	await form
		.getByRole('button', {
			name: m.field_row_reset({ label: ledfxTexts.schemas_max_frequencies_title })
		})
		.click();
	await expect.poll(frequencies).toEqual([350, 2000, 15000]);
});

test('let quiet sounds get bright too', async ({ page, request }) => {
	await page.goto('/#/audio');
	const form = page.getByRole('region', { name: m.audio_bands() });
	const quiet = form.locator('[data-field="normalization"]').getByRole('combobox');
	await expect(quiet).toContainText(ledfxTexts.schemas_normalization_choice_gain);
	await quiet.click();
	await page.getByRole('option', { name: ledfxTexts.schemas_normalization_choice_pcen }).click();
	const normalization = async () => (await sectionOf(request, 'melbanks')).normalization;
	await expect.poll(normalization).toBe('pcen');
	await form
		.getByRole('button', {
			name: m.field_row_reset({ label: ledfxTexts.schemas_normalization_title })
		})
		.click();
	await expect.poll(normalization).toBe('gain');
});

test('an input that LedFx refuses isn’t chosen', async ({ page, ledfx }) => {
	const beats = [];
	for (const name of ['Kitchen radio', 'Bedroom radio'])
		beats.push(await playBeat(ledfx.url, name));
	await chooseInput(ledfx.url, 'Bedroom radio');
	await page.goto('/#/audio');
	const kitchen = page.getByRole('radio', { name: 'Kitchen radio' });
	const bedroom = page.getByRole('radio', { name: 'Bedroom radio' });
	await expect(bedroom).toBeChecked();
	await page.route('**/api/v2/config', (route) =>
		route.request().method() === 'PATCH'
			? route.fulfill({ status: 500, json: {} })
			: route.continue()
	);
	await kitchen.click();
	await expect(page.getByText(m.audio_input_refused({ name: 'Kitchen radio' }))).toBeVisible();
	await expect(kitchen).not.toBeChecked();
	await expect(bedroom).toBeChecked();
	for (const beat of beats) beat.stop();
});

test('says what helps when the lights react too little', async ({ page }) => {
	await page.goto('/#/audio');
	const help = page.getByRole('region', { name: m.react_more_title() });
	await help.getByRole('link', { name: /^Shelf strip/ }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
});
