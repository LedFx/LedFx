import type { APIRequestContext } from '@playwright/test';
import { chooseInput, playBeat } from '../scripts/sound.ts';
import { DESK, expect, read, ROOM, SHELF, test } from './fixtures/ledfx';
import { addScene, removeScene } from './fixtures/scenes';
import { m } from '../src/lib/paraglide/messages.js';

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
	await page.getByRole('link', { name: 'Audio' }).click();
	const status = page.getByRole('region', { name: 'What LedFx hears' }).getByRole('status');
	await expect(page.getByText('LedFx can’t hear anything.')).toBeVisible();
	await page.getByRole('radio', { name: 'Kitchen radio' }).check();
	await expect(page.getByRole('radio', { name: 'Kitchen radio' })).toBeChecked();
	await request.put(`/api/v2/virtuals/${DESK}/effect`, { data: { type: 'energy' } });
	await expect(status).toContainText('hears sound');
	const part = page.getByRole('group', { name: 'Part of the song' });
	await expect(part.locator('[aria-current]')).toHaveText(/Normal|Build|Drop|Breakdown/);

	// How loud it is, and the mark at the setting, which moves with it.
	const level = page.getByTestId('sound-level');
	const [loud, mark] = [level.locator('div'), level.locator('span')];
	await expect.poll(async () => (await loud.boundingBox())!.width).toBeGreaterThan(50);
	const minimum = page.getByRole('spinbutton', { name: 'Loudest sound that counts as silence' });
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
	await expect(status).toContainText('hears sound');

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
	await page.getByRole('button', { name: 'Advanced' }).first().click();
	const method = page.getByRole('combobox', { name: 'How to find the beat' });
	await expect(method).toHaveText('With a small neural network (beatnn)');
	await method.click();
	await page.getByRole('option', { name: 'As in LedFx 2' }).click();
	await expect.poll(stored).toBe('default');
	await page.getByRole('button', { name: 'Reset How to find the beat' }).click();
	await expect.poll(stored).toBe('beatnn');
	await expect(method).toHaveText('With a small neural network (beatnn)');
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
	const silence = page.getByRole('region', { name: 'When the sound stops' });
	const stored = async () => (await read(request, '/api/v2/config')).silence_scene;
	const what = silence.getByRole('combobox', { name: 'What to do' });
	await what.click();
	await page.getByRole('option', { name: 'Stop sending to the lights' }).click();
	await expect.poll(async () => (await stored()).action).toEqual({ type: 'let_go' });
	await what.click();
	await page.getByRole('option', { name: 'Start a scene' }).click();
	await expect(silence).toContainText('Nothing has changed yet.');
	expect((await stored()).action).toEqual({ type: 'let_go' });
	await silence.getByRole('combobox', { name: 'Scene', exact: true }).click();
	await page.getByRole('option', { name: 'Quiet' }).click();
	await expect(silence).not.toContainText('Nothing has changed yet.');
	const seconds = silence.getByRole('spinbutton', { name: 'Time of silence (seconds)' });
	await seconds.fill('0.5');
	await seconds.press('Enter');
	await silence.getByRole('switch', { name: 'Change the lights when the sound stops' }).click();
	await expect
		.poll(stored)
		.toEqual({ enabled: true, action: { type: 'scene', scene_id: scene }, timeout_s: 0.5 });

	const patience = { timeout: 15_000 };
	const desk = page.getByRole('article').filter({ hasText: 'Desk' });
	const setMinimum = (min_volume: number) =>
		request.put('/api/config', { data: { audio: { min_volume } } });
	await page.goto('/#/');
	await expect(desk).toContainText('Energy');
	await setMinimum(1);
	await expect(desk).toContainText('Single Color', { ...patience, ignoreCase: true });
	await setMinimum(0.2);
	await expect(desk).toContainText('Energy', patience);

	await page.request.patch('/api/v2/config', {
		data: { silence_scene: { action: { type: 'dark' } } }
	});
	await setMinimum(1);
	await expect(desk.getByRole('switch')).not.toBeChecked(patience);
	await setMinimum(0.2);
	await expect(desk.getByRole('switch')).toBeChecked(patience);
	await expect(desk).toContainText('Energy');

	beat.stop();
	await request.put('/api/config', { data: { silence_scene: { enabled: false } } });
	await removeScene(request, scene);
	await request.delete(`/api/v2/virtuals/${DESK}/effect`);
});

test('one press makes a soft warm light for when the sound stops', async ({ page, request }) => {
	await page.goto('/#/audio');
	const make = page.getByRole('button', { name: 'Make a warm light' });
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
	await expect(page.getByText('The warm light couldn’t be made')).toBeVisible();
	await expect(make).toBeEnabled();
	await make.click();
	await expect(page.getByText('your lights turn soft and warm')).toBeVisible();
	await expect(make).toBeHidden();
	const { enabled, action } = (await read(request, '/api/v2/config')).silence_scene;
	expect(enabled).toBe(true);
	const scenes: { id: string; name: string; virtuals: { virtual_id: string }[] }[] = await read(
		request,
		'/api/v2/scenes'
	);
	const warm = scenes.filter(({ name }) => name.startsWith('Warm light'));
	expect(warm).toHaveLength(1);
	const { id, virtuals } = warm[0]!;
	expect(action).toEqual({ type: 'scene', scene_id: id });
	expect(virtuals.map(({ virtual_id }) => virtual_id)).not.toContain(ROOM); // it shares their LEDs
	const silence = page.getByRole('region', { name: 'When the sound stops' });
	await expect(silence.getByRole('combobox', { name: 'Scene', exact: true })).toContainText(
		'Warm light'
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
	const make = page.getByRole('button', { name: 'Make a warm light' });
	const what = page
		.getByRole('region', { name: 'When the sound stops' })
		.getByRole('combobox', { name: 'Scene', exact: true });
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
	const form = page.getByRole('region', { name: 'How the sound is split' });
	const highest = form.getByRole('textbox', { name: 'Highest frequencies (Hz)' });
	await expect(highest).toHaveValue('350, 2000, 15000');
	await highest.fill('400 2000, 12000');
	await highest.press('Enter');
	const frequencies = async () => (await sectionOf(request, 'melbanks')).max_frequencies;
	await expect.poll(frequencies).toEqual([400, 2000, 12000]);
	await highest.fill('400, high');
	await highest.press('Enter');
	await expect(form.getByRole('alert')).toBeVisible();
	await expect(highest).toHaveValue('400, 2000, 12000');
	await form.getByRole('button', { name: 'Reset Highest frequencies (Hz)' }).click();
	await expect.poll(frequencies).toEqual([350, 2000, 15000]);
});

test('let quiet sounds get bright too, where the page says it', async ({ page, request }) => {
	await page.goto('/#/audio');
	const help = page.getByRole('region', { name: 'Should the lights react more?' });
	await expect(help).toContainText(
		'change “Quiet sounds” to “Get bright too”, under “How the sound is split”'
	);
	const form = page.getByRole('region', { name: 'How the sound is split' });
	const quiet = form.getByRole('combobox', { name: 'Quiet sounds' });
	await expect(quiet).toContainText('Stay darker than loud ones');
	await quiet.click();
	await page.getByRole('option', { name: 'Get bright too' }).click();
	const normalization = async () => (await sectionOf(request, 'melbanks')).normalization;
	await expect.poll(normalization).toBe('pcen');
	await form.getByRole('button', { name: 'Reset Quiet sounds' }).click();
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
	await expect(page.getByText('LedFx can’t listen to “Kitchen radio”')).toBeVisible();
	await expect(kitchen).not.toBeChecked();
	await expect(bedroom).toBeChecked();
	for (const beat of beats) beat.stop();
});

test('says what helps when the lights react too little', async ({ page }) => {
	await page.goto('/#/audio');
	const help = page.getByRole('region', { name: 'Should the lights react more?' });
	await help.getByRole('link', { name: /^Shelf strip/ }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
});
