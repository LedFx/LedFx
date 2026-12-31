import type { Locator } from '@playwright/test';
import { expect, PANEL, SHELF, test, read, choose } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

/** Saves the settings of now in the preset, by whichever of the names it has. */
const updateOf = (presets: Locator, first: string, second: string) => {
	const named = (name: string) =>
		presets.getByRole('button', { name: m.action_update_name({ name }) });
	return named(first).or(named(second));
};

test('use a preset, change it, save it, rename it, remove it', async ({ page, request }) => {
	await page.goto(`/#/lights/${SHELF}`);
	const presets = page.getByRole('region', { name: m.shared_presets() });
	const preset = (name: string) => presets.getByRole('button', { name, exact: true });
	await expect(preset(m.presets_default())).toHaveAttribute('aria-pressed', 'true');

	await preset('Cascade').click();
	await expect(preset('Cascade')).toHaveAttribute('aria-pressed', 'true');
	await expect(preset(m.presets_default())).toHaveAttribute('aria-pressed', 'false');

	// Settings between two steps of a slider stay as they are.
	await expect(page.locator('[data-field="frequency"]').getByRole('spinbutton')).toHaveValue(
		'0.32'
	);

	// A change makes it something else, which can be saved.
	const speed = page.locator('[data-field="speed"]').getByRole('spinbutton');
	await speed.fill('7');
	await speed.press('Enter');
	await expect(preset('Cascade')).toHaveAttribute('aria-pressed', 'false');
	await presets.getByRole('button', { name: m.preset_picker_save_as() }).click();
	await page.getByRole('textbox', { name: m.shared_name() }).fill('Quick');
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await expect(preset('Quick')).toHaveAttribute('aria-pressed', 'true');

	// The same name again replaces it, and says so first. Also after a rename.
	await choose(page, 'Quick', m.action_rename_more(), presets);
	await page.getByRole('textbox', { name: m.shared_name() }).fill('Fast');
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await expect(preset('Fast')).toBeVisible();
	await speed.fill('8');
	await speed.press('Enter');
	await presets.getByRole('button', { name: m.preset_picker_save_as() }).click();
	await page.getByRole('textbox', { name: m.shared_name() }).fill('fast');
	await expect(page.getByText(m.preset_picker_taken())).toBeVisible();
	await page.getByRole('button', { name: m.action_replace(), exact: true }).click();
	await expect(preset('Fast')).toHaveAttribute('aria-pressed', 'true');
	await preset(m.presets_default()).click();
	await preset('Fast').click();
	await expect(speed).toHaveValue('8');
	await expect(presets.getByRole('button', { name: /^fast$/i })).toHaveCount(1);
	await choose(page, 'Fast', m.action_rename_more(), presets);
	await page.getByRole('textbox', { name: m.shared_name() }).fill('Quicker');
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();

	// One of your own can't be renamed to another's name.
	await presets.getByRole('button', { name: m.preset_picker_save_as() }).click();
	await page.getByRole('textbox', { name: m.shared_name() }).fill('Slower');
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await choose(page, 'Slower', m.action_rename_more(), presets);
	await expect(page.getByRole('button', { name: m.action_save(), exact: true })).toBeEnabled();
	await page.getByRole('textbox', { name: m.shared_name() }).fill('quicker');
	await expect(page.getByText(m.shared_name_taken())).toBeVisible();
	await expect(page.getByRole('button', { name: m.action_save(), exact: true })).toBeDisabled();
	await page.getByRole('button', { name: m.action_cancel() }).click();
	await choose(page, 'Slower', m.action_remove_more(), presets);
	await page.getByRole('dialog').getByRole('button', { name: m.action_remove() }).click();
	await preset('Quicker').click();

	// Renamed elsewhere.
	const { type } = (await read(request, `/api/v2/virtuals/${SHELF}`)).effect;
	const all: { id: string; name: string }[] = await (
		await request.get(`/api/v2/effects/${type}/presets`)
	).json();
	const { id } = all.find(({ name }) => name === 'Quicker')!;
	await request.patch(`/api/v2/effects/${type}/presets/${id}`, { data: { name: 'Quickest' } });
	await choose(page, 'Quickest', m.action_remove_more(), presets);
	await page.getByRole('dialog').getByRole('button', { name: m.action_remove() }).click();
	await expect(preset('Quickest')).toBeHidden();

	await preset(m.presets_default()).click();
	await expect(speed).toHaveValue('1');
});

test('of two presets that are alike, the one that was chosen can be removed', async ({
	page,
	request
}) => {
	await page.goto(`/#/lights/${SHELF}`);
	const presets = page.getByRole('region', { name: m.shared_presets() });
	const preset = (name: string) => presets.getByRole('button', { name, exact: true });
	const { type } = (await read(request, `/api/v2/virtuals/${SHELF}`)).effect;
	for (const name of ['Party', 'Party again']) {
		const answer = await request.post(`/api/v2/effects/${type}/presets`, {
			data: { name, config: { speed: 6 } }
		});
		expect(answer.status()).toBe(201);
	}
	await preset('Party again').click();
	await expect(preset('Party again')).toHaveAttribute('aria-pressed', 'true');
	await expect(preset('Party')).toHaveAttribute('aria-pressed', 'false');
	for (const name of ['Party again', 'Party']) {
		await preset(name).click();
		await choose(page, name, m.action_remove_more(), presets);
		await page.getByRole('dialog').getByRole('button', { name: m.action_remove() }).click();
		await expect(preset(name)).toBeHidden();
	}
	await preset(m.presets_default()).click();
	await expect(preset(m.presets_default())).toHaveAttribute('aria-pressed', 'true');
});

test('what is changed in a preset of your own can be kept in it', async ({ page, request }) => {
	const { type } = (await read(request, `/api/v2/virtuals/${SHELF}`)).effect;
	const all = `/api/v2/effects/${type}/presets`;
	const made = await request.post(all, { data: { name: 'Party', config: { speed: 6 } } });
	const { id } = await made.json();
	const kept = async () => (await read(request, `${all}/${id}`)).effect.config.speed;
	await page.goto(`/#/lights/${SHELF}`);
	const presets = page.getByRole('region', { name: m.shared_presets() });
	const preset = (name: string) => presets.getByRole('button', { name, exact: true });
	const update = updateOf(presets, 'Party', 'Feast');
	const speed = page.locator('[data-field="speed"]').getByRole('spinbutton');
	const setSpeed = async (to: string) => {
		await speed.fill(to);
		await speed.press('Enter');
	};

	// LedFx's own stay as they are.
	await preset('Cascade').click();
	await expect(preset('Cascade')).toHaveAttribute('aria-pressed', 'true');
	await setSpeed('7');
	await expect(preset('Cascade')).toHaveAttribute('aria-pressed', 'false');
	await expect(preset(m.action_update_name({ name: 'Cascade' }))).toBeHidden();
	await expect(update).toBeHidden();

	await preset('Party').click();
	await expect(preset('Party')).toHaveAttribute('aria-pressed', 'true');
	await expect(update).toBeHidden();
	await setSpeed('8');
	await expect(update).toHaveText(m.action_update_name({ name: 'Party' }));
	await setSpeed('6');
	await expect(update).toBeHidden();

	// If LedFx refuses it, it says so, and the button stays.
	await setSpeed('8');
	await page.route('**/save-preset', (route) => route.abort());
	await update.click();
	await expect(page.getByText(m.preset_picker_not_saved({ name: 'Party' }))).toBeVisible();
	await expect(update).toBeEnabled();
	expect(await kept()).toBe(6);
	await page.unroute('**/save-preset');

	await update.press('Enter');
	await expect(page.getByText(m.preset_picker_saved({ name: 'Party' }))).toBeVisible();
	await expect(update).toBeHidden();
	await expect(preset('Party')).toHaveAttribute('aria-pressed', 'true');
	await expect(presets.getByRole('heading', { name: m.shared_presets() })).toBeFocused();
	expect(await kept()).toBe(8);

	// Also when it was applied before the page opened, and after it got another name elsewhere.
	await page.reload();
	await expect(preset('Party')).toHaveAttribute('aria-pressed', 'true');
	await setSpeed('9');
	await expect(update).toHaveText(m.action_update_name({ name: 'Party' }));
	await request.patch(`${all}/${id}`, { data: { name: 'Feast' } });
	await expect(update).toHaveText(m.action_update_name({ name: 'Feast' }));
	await update.click();
	await expect(preset('Feast')).toHaveAttribute('aria-pressed', 'true');
	expect(await kept()).toBe(9);

	// One that is gone can't be updated.
	await setSpeed('10');
	await expect(update).toBeVisible();
	await request.delete(`${all}/${id}`);
	await expect(update).toBeHidden();
	await preset(m.presets_default()).click();
	await expect(preset(m.presets_default())).toHaveAttribute('aria-pressed', 'true');
});

test('no preset gets the settings of another one that starts meanwhile', async ({
	page,
	request
}) => {
	const { type } = (await read(request, `/api/v2/virtuals/${SHELF}`)).effect;
	const all = `/api/v2/effects/${type}/presets`;
	const made = await request.post(all, { data: { name: 'Party', config: { speed: 6 } } });
	const { id } = await made.json();
	const kept = async () => await read(request, `${all}/${id}`);
	await page.goto(`/#/lights/${SHELF}`);
	const presets = page.getByRole('region', { name: m.shared_presets() });
	const preset = (name: string) => presets.getByRole('button', { name, exact: true });
	const update = updateOf(presets, 'Party', 'Feast');
	const setSpeed = async (to: string) => {
		const speed = page.locator('[data-field="speed"]').getByRole('spinbutton');
		await speed.fill(to);
		await speed.press('Enter');
	};
	const asked: string[] = [];
	page.on('request', (each) => {
		if (/(apply|save)-preset$/.test(each.url())) asked.push(each.url().split('/').at(-1)!);
	});
	/** Presses the second one while LedFx still has the first one's request. */
	const pressBoth = async (first: Locator, second: Locator, what: string) => {
		asked.length = 0;
		let goOn = () => {};
		const held = new Promise<void>((done) => (goOn = done));
		await page.route(`**/${what}`, async (route) => {
			await held;
			await route.continue();
		});
		await first.click();
		await expect.poll(() => asked).toEqual([what]);
		await second.dispatchEvent('click');
		goOn();
		await expect(update).toBeHidden();
		await page.unroute(`**/${what}`);
		expect(asked).toEqual([what]);
	};

	await preset('Party').click();
	await expect(preset('Party')).toHaveAttribute('aria-pressed', 'true');
	await setSpeed('8');
	await pressBoth(update, preset('Cascade'), 'save-preset');
	await expect(preset('Party')).toHaveAttribute('aria-pressed', 'true');
	expect((await kept()).effect.config.speed).toBe(8);

	await setSpeed('9');
	await expect(update).toBeVisible();
	await pressBoth(preset('Cascade'), update, 'apply-preset');
	await expect(preset('Cascade')).toHaveAttribute('aria-pressed', 'true');
	expect((await kept()).effect.config.speed).toBe(8);

	// One that gets another name before LedFx has the last change is still the same one.
	await preset('Party').click();
	await expect(preset('Party')).toHaveAttribute('aria-pressed', 'true');
	let goOn = () => {};
	const held = new Promise<void>((done) => (goOn = done));
	await setSpeed('9');
	await expect(update).toBeVisible();
	await page.route(`**/virtuals/${SHELF}/effect`, async (route) => {
		await held;
		await route.continue();
	});
	await setSpeed('10');
	await update.click();
	await request.patch(`${all}/${id}`, { data: { name: 'Feast' } });
	await expect(preset('Feast')).toBeVisible();
	goOn();
	await expect(preset('Feast')).toHaveAttribute('aria-pressed', 'true');
	await expect(preset('Party')).toBeHidden();
	expect(await kept()).toMatchObject({ name: 'Feast', effect: { config: { speed: 10 } } });

	await request.delete(`${all}/${id}`);
	await preset(m.presets_default()).click();
	await expect(preset(m.presets_default())).toHaveAttribute('aria-pressed', 'true');
});

test('no preset gets the settings of another effect that starts meanwhile', async ({
	page,
	request
}) => {
	const effect = `/api/v2/virtuals/${SHELF}/effect`;
	const { type } = await read(request, effect);
	const all = `/api/v2/effects/${type}/presets`;
	const made = await request.post(all, { data: { name: 'Party', config: { speed: 6 } } });
	const { id } = await made.json();
	const names = async (of: string) =>
		(await read(request, `/api/v2/effects/${of}/presets`)).map(
			(each: { name: string }) => each.name
		);
	await page.goto(`/#/lights/${SHELF}`);
	const presets = page.getByRole('region', { name: m.shared_presets() });
	await presets.getByRole('button', { name: 'Party', exact: true }).click();
	const speed = page.locator('[data-field="speed"]').getByRole('spinbutton');
	await expect(speed).toHaveValue('6');
	await speed.fill('8');
	await speed.press('Enter');

	const others = await names('gradient');
	await page.route('**/save-preset', async (route) => {
		await request.put(effect, { data: { type: 'gradient' } });
		await route.continue();
	});
	await presets.getByRole('button', { name: m.action_update_name({ name: 'Party' }) }).click();
	await expect(page.getByText(m.preset_picker_not_saved({ name: 'Party' }))).toBeVisible();
	expect(await names('gradient')).toEqual(others);
	expect((await read(request, `${all}/${id}`)).effect.config.speed).toBe(6);

	await page.unroute('**/save-preset');
	await request.delete(`${all}/${id}`);
	await request.put(effect, { data: { type } });
});

test('a preset of a part of a Blender can be updated too', async ({ page, request }) => {
	const effect = `/api/v2/virtuals/${PANEL}/effect`;
	const before = await read(request, effect);
	const parts = { mask: { type: 'rainbow', config: {} } };
	await request.put(effect, { data: { type: 'blender', config: {}, parts } });
	const all = '/api/v2/effects/rainbow/presets';
	const made = await request.post(all, { data: { name: 'Mist', config: { speed: 6 } } });
	const { id } = await made.json();
	await page.goto(`/#/lights/${PANEL}`);
	await page.locator('[data-part="mask"]').click();
	const presets = page.getByRole('region', { name: m.shared_presets() });
	await presets.getByRole('button', { name: 'Mist', exact: true }).click();
	const speed = page.locator('[data-field="speed"]').getByRole('spinbutton');
	await expect(speed).toHaveValue('6');
	await speed.fill('8');
	await speed.press('Enter');
	await presets.getByRole('button', { name: m.action_update_name({ name: 'Mist' }) }).click();
	await expect(page.getByText(m.preset_picker_saved({ name: 'Mist' }))).toBeVisible();
	expect((await read(request, `${all}/${id}`)).effect.config.speed).toBe(8);
	await request.delete(`${all}/${id}`);
	await request.put(effect, { data: { type: before.type, config: before.config } });
});
