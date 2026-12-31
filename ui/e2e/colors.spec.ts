import { DESK, expect, SHELF, test, read } from './fixtures/ledfx';
import { isGreen } from './fixtures/pixels';
import { m } from '../src/lib/paraglide/messages.js';

test('make a gradient of your own, keep it, and remove it', async ({ page, request }) => {
	const effect = `/api/v2/virtuals/${SHELF}/effect`;
	await request.put(effect, { data: { type: 'gradient' } });
	const stored = async () => (await read(request, effect)).config.gradient;
	const own = async () =>
		(await read(request, '/api/v2/gradients'))
			.filter(({ builtin }: { builtin: boolean }) => !builtin)
			.map(({ name }: { name: string }) => name);

	await page.goto(`/#/lights/${SHELF}`);
	const field = page.locator('[data-field=gradient]');
	const trigger = field.getByRole('button', { name: /^Gradient / });
	await trigger.click();
	await page.getByRole('button', { name: 'Ocean' }).click();
	await expect(trigger).toHaveText('Ocean');
	await trigger.click();
	await page.getByRole('button', { name: 'Change “Ocean”' }).click();
	const editor = page.getByRole('group', { name: 'Gradient' });
	await editor.getByRole('button', { name: 'Add a color', exact: true }).click();
	await expect(editor.getByRole('slider')).toHaveCount(3);
	await editor.getByLabel('Color 2', { exact: true }).fill('#ff8000');
	const middle = editor.getByRole('slider', {
		name: m.gradient_editor_place({ color: '#ff8000' })
	});
	await middle.focus();
	await middle.press('ArrowRight');
	await expect
		.poll(stored)
		.toBe('linear-gradient(90deg, rgb(0, 255, 255) 0%, rgb(255, 128, 0) 51%, rgb(0, 0, 255) 100%)');

	const percent = editor.getByRole('spinbutton', { name: m.gradient_editor_share({ number: 2 }) });
	await percent.fill('66.6');
	await percent.press('Tab');
	await expect.poll(stored).toContain('rgb(255, 128, 0) 66.6%');
	await percent.fill('51');
	await percent.press('Tab');
	await expect.poll(stored).toContain('rgb(255, 128, 0) 51%');

	const name = page.getByRole('textbox', { name: 'Name for this gradient' });
	const keep = page.getByRole('button', { name: 'Save', exact: true });
	await name.fill('rainbow');
	await expect(page.getByText('This name is taken.')).toBeVisible();
	await expect(keep).toBeDisabled();
	await name.fill('Harbour');
	await name.press('Enter');
	await expect(trigger).toHaveText('Harbour');
	expect(await own()).toContain('Harbour');
	await expect.poll(stored).toMatch(/^grd_/);

	await page.getByRole('button', { name: 'Remove “Harbour”' }).click();
	const asks = page.getByRole('dialog', { name: 'Remove “Harbour”?' });
	await expect(asks).toContainText('This setting stays as it is');
	await asks.getByRole('button', { name: 'Remove', exact: true }).click();
	await expect(asks).toBeHidden();
	await expect(trigger).toHaveText('Custom');
	expect(await own()).not.toContain('Harbour');
	expect(await stored()).toContain('rgb(255, 128, 0) 51%');
	await request.put(effect, { data: { type: 'rainbow' } });
});

test('a light follows a saved color when another light changes it', async ({ page, request }) => {
	const effectOf = (light: string) => `/api/v2/virtuals/${light}/effect`;
	const colorOf = async (light: string) => (await read(request, effectOf(light))).config.color;
	const saved = { name: 'Dusk', value: '#4b0082' };
	const dusk = await (await request.post('/api/v2/colors', { data: saved })).json();
	for (const light of [SHELF, DESK]) {
		await request.put(effectOf(light), { data: { type: 'single_color' } });
	}

	const color = page
		.locator('[data-field=color]')
		.getByRole('button', { name: 'Color', exact: true });
	for (const light of [DESK, SHELF]) {
		await page.goto(`/#/lights/${light}`);
		await color.click();
		await page.getByRole('button', { name: 'Dusk', exact: true }).click();
		await expect.poll(() => colorOf(light)).toBe(dusk.id);
	}

	// Mixing another only changes this light, until it takes the place of the saved one.
	await page.getByLabel('Any color').fill('#6a1b9a');
	await expect.poll(() => colorOf(SHELF)).toBe('#6a1b9a');
	await expect(page.getByLabel('Name for this color')).toHaveValue('Dusk');
	await expect(page.getByText('“Dusk” changes everywhere it is used.')).toBeVisible();
	await page.getByRole('button', { name: 'Replace' }).click();
	await expect.poll(() => colorOf(SHELF)).toBe(dusk.id);
	expect(await colorOf(DESK)).toBe(dusk.id);

	// The desk still uses it, so it can't be removed, and both lights keep it.
	const asks = page.getByRole('dialog', { name: 'Remove “Dusk”?' });
	const uses = asks.getByRole('list', { name: 'What uses it' }).getByRole('listitem');
	await page.getByRole('button', { name: 'Remove “Dusk”' }).click();
	await expect(uses).toHaveText(['Shelf strip', 'Desk']);
	await expect(asks.getByRole('button', { name: 'Remove', exact: true })).toBeDisabled();
	await asks.getByRole('button', { name: 'Cancel' }).click();
	expect(await colorOf(SHELF)).toBe(dusk.id);

	// Once only the desk has it, its setting lets go and LedFx removes it.
	await request.put(effectOf(SHELF), { data: { type: 'rainbow' } });
	await page.goto(`/#/lights/${DESK}`);
	await color.click();
	await page.getByRole('button', { name: 'Remove “Dusk”' }).click();
	await asks.getByRole('button', { name: 'Remove', exact: true }).click();
	await expect
		.poll(() => read(request, '/api/v2/colors').then((all) => JSON.stringify(all)))
		.not.toContain('Dusk');
	expect(await colorOf(DESK)).toBe('#6a1b9a'); // Dusk's look when it went
	// As they were, for the tests after this one.
	await request.put(effectOf(SHELF), { data: { type: 'rainbow' } });
	expect((await request.delete(effectOf(DESK))).ok()).toBe(true);
});

test('a setting keeps its saved color when another of the light has it too', async ({
	page,
	request
}) => {
	const effect = `/api/v2/virtuals/${SHELF}/effect`;
	const data = { name: 'Dusk', value: '#4b0082' };
	const dusk = await (await request.post('/api/v2/colors', { data })).json();
	const config = { color_lows: dusk.id, color_mids: dusk.id };
	expect((await request.put(effect, { data: { type: 'energy', config } })).ok()).toBe(true);
	await page.goto(`/#/lights/${SHELF}`);
	await page.getByRole('button', { name: 'Color of the bass', exact: true }).click();
	await page.getByRole('button', { name: 'Remove “Dusk”' }).click();
	const asks = page.getByRole('dialog', { name: 'Remove “Dusk”?' });
	await asks.getByRole('button', { name: 'Remove', exact: true }).click();
	// LedFx names the light only, so just its refusal tells.
	await expect(asks.getByRole('alert')).toBeVisible();
	await expect
		.poll(async () => (await read(request, effect)).config)
		.toMatchObject({ color_lows: dusk.id, color_mids: dusk.id });
	await asks.getByRole('button', { name: 'Cancel' }).click();

	await request.put(effect, { data: { type: 'rainbow' } });
	expect((await request.delete(`/api/v2/colors/${dusk.id}`)).ok()).toBe(true);
});

test('your own colors have a page, where a light that has one follows it', async ({
	page,
	request
}) => {
	const effect = `/api/v2/virtuals/${SHELF}/effect`;
	const colorOfShelf = async () => (await read(request, effect)).config.color;
	const own = async (): Promise<{ id: string; name: string; value: string }[]> =>
		(await read(request, '/api/v2/colors')).filter(({ builtin }: { builtin: boolean }) => !builtin);
	await request.put(effect, { data: { type: 'single_color' } });

	await page.goto('/#/');
	await page.getByRole('link', { name: 'Colors' }).click();
	await expect(page.getByRole('heading', { level: 1, name: 'Colors' })).toBeVisible();
	await expect(page.getByRole('region', { name: 'LedFx’s colors' })).toContainText('red');

	await page.getByRole('button', { name: 'New color' }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByLabel('Name').fill('red');
	await expect(dialog.getByText('This name is taken.')).toBeVisible();
	await dialog.getByLabel('Name').fill('Lagoon');
	await dialog.getByLabel('Color', { exact: true }).fill('#00ff00');
	await dialog.getByRole('button', { name: 'Save' }).click();
	await expect(dialog).toBeHidden();
	const id = (await own()).find(({ name }) => name === 'Lagoon')!.id;
	const reef = async () => (await own()).find((each) => each.id === id);

	await page.getByRole('button', { name: 'More for “Lagoon”' }).click();
	await page.getByRole('menuitem', { name: 'Rename…' }).click();
	await dialog.getByLabel('Name').fill('Reef');
	await dialog.getByRole('button', { name: 'Save' }).click();
	await expect(page.getByRole('button', { name: 'Reef', exact: true })).toBeVisible();
	expect((await reef())?.name).toBe('Reef');

	// The popover at a light leads here, and back there the light takes it.
	await page.goto(`/#/lights/${SHELF}`);
	const trigger = page
		.locator('[data-field=color]')
		.getByRole('button', { name: 'Color', exact: true });
	await trigger.click();
	await page.getByRole('button', { name: 'Reef', exact: true }).click();
	await expect.poll(colorOfShelf).toBe(id);
	await page.getByRole('link', { name: 'All your colors' }).click();
	await expect(page.getByText('On Shelf strip')).toBeVisible();

	await page.getByRole('button', { name: 'Reef', exact: true }).click();
	await expect(dialog.getByText('changes at once')).toBeVisible();
	const preview = dialog.getByLabel('Live preview of “Shelf strip”');
	await expect.poll(() => isGreen(preview)).toBe(true);
	await dialog.getByLabel('Color', { exact: true }).fill('#0000ff');
	await expect.poll(async () => (await reef())?.value).toBe('#0000ff');
	await expect.poll(() => isGreen(preview)).toBe(false);
	expect(await colorOfShelf()).toBe(id);
	await dialog.getByRole('button', { name: 'Done' }).click();

	// What follows it is named, and it stays for as long as anything does.
	const scene = await request.post('/api/v2/scenes', {
		data: {
			name: 'Sea',
			virtuals: [
				{
					virtual_id: SHELF,
					action: 'activate',
					effect: { type: 'single_color', config: { color: id } }
				}
			]
		}
	});
	const { id: sceneId } = await scene.json();
	const presets = '/api/v2/effects/single_color/presets';
	expect(
		(await request.post(`/api/v2/virtuals/${SHELF}/save-preset`, { data: { name: 'Deep' } })).ok()
	).toBe(true);
	const presetId = (await read(request, presets)).find(
		({ name }: { name: string }) => name === 'Deep'
	).id;
	await page.getByRole('button', { name: 'Reef', exact: true }).click();
	const uses = dialog.getByRole('list', { name: 'What uses it' }).getByRole('listitem');
	await expect(uses).toHaveText([/^Sea\s+a scene$/, /^Deep\s+a preset of “Single Color”$/i]);
	await dialog.getByRole('button', { name: 'Done' }).click();

	await page.getByRole('button', { name: 'More for “Reef”' }).click();
	await page.getByRole('menuitem', { name: 'Remove…' }).click();
	await expect(uses).toHaveText(['Shelf strip', /^Sea/, /^Deep/]);
	await expect(dialog.getByRole('button', { name: 'Remove' })).toBeDisabled();
	await dialog.getByRole('button', { name: 'Cancel' }).click();

	expect((await request.delete(`/api/v2/scenes/${sceneId}`)).ok()).toBe(true);
	expect((await request.delete(`${presets}/${presetId}`)).ok()).toBe(true);
	await request.put(effect, { data: { type: 'rainbow' } });
	// The effect it had is in the light's history, which keeps the look and not the id.
	await page.getByRole('button', { name: 'More for “Reef”' }).click();
	await page.getByRole('menuitem', { name: 'Remove…' }).click();
	await dialog.getByRole('button', { name: 'Remove' }).click();
	await expect(dialog).toBeHidden();
	await expect(page.getByRole('button', { name: 'Reef', exact: true })).toBeHidden();
	expect(await reef()).toBeUndefined();
});

test('a dialog that was cancelled does nothing when LedFx answers late', async ({
	page,
	request
}) => {
	const data = { name: 'Reef', value: '#00ff00' };
	const { id } = await (await request.post('/api/v2/colors', { data })).json();
	let answer = () => {};
	await page.route(`**/api/v2/colors/${id}`, async (route) => {
		await new Promise<void>((resolve) => (answer = resolve));
		if (route.request().method() !== 'DELETE') return route.fallback();
		await route.fulfill({ status: 503, json: { title: 'Unavailable', status: 503 } });
	});
	/** Lets LedFx answer, and the page draw what came of it. */
	const settle = async () => {
		const response = page.waitForResponse(`**/api/v2/colors/${id}`);
		answer();
		await (await response).finished();
		await page.evaluate(
			() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))
		);
	};
	const choose = async (what: string) => {
		await page.getByRole('button', { name: 'More for “Reef”' }).click();
		await page.getByRole('menuitem', { name: what }).click();
	};
	const dialog = page.getByRole('dialog');
	const cancel = dialog.getByRole('button', { name: 'Cancel' });
	await page.goto('/#/colors');

	// Its card's menu does what a press on it does.
	await choose('Change…');
	await dialog.getByRole('button', { name: 'Done' }).click();

	// It succeeds, and the dialog that is open by then stays.
	await choose('Rename…');
	await dialog.getByRole('button', { name: 'Save' }).click();
	await cancel.click();
	await expect(dialog).toBeHidden();
	await choose('Rename…');
	await settle();
	await expect(dialog).toHaveAttribute('data-state', 'open');
	await cancel.click();
	await expect(dialog).toBeHidden();

	// It is refused, and the dialog doesn't come back.
	await choose('Remove…');
	await dialog.getByRole('button', { name: 'Remove' }).click();
	await cancel.click();
	await expect(dialog).toBeHidden();
	await settle();
	await expect(dialog).toBeHidden();

	expect((await request.delete(`/api/v2/colors/${id}`)).ok()).toBe(true);
});

test('make a gradient on the page, change it and remove it', async ({ page, request }) => {
	const own = async (): Promise<{ name: string; value: string }[]> =>
		(await read(request, '/api/v2/gradients')).filter(
			({ builtin }: { builtin: boolean }) => !builtin
		);
	const harbour = async () => (await own()).find(({ name }) => name === 'Harbour');
	await page.goto('/#/colors');
	await page.getByRole('button', { name: 'New gradient' }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByLabel('Name').fill('Harbour');
	await dialog.getByLabel('Color 1', { exact: true }).fill('#00ff00');
	await dialog.getByRole('button', { name: 'Save' }).click();
	await expect(dialog).toBeHidden();

	await page.getByRole('button', { name: 'Harbour', exact: true }).click();
	await expect(dialog.getByText(m.swatch_dialog_no_light())).toBeVisible();
	await dialog.getByRole('button', { name: 'Add a color', exact: true }).click();
	await expect.poll(async () => (await harbour())?.value).toContain('50%');
	await dialog.getByRole('button', { name: 'Done' }).click();

	await page.getByRole('button', { name: 'More for “Harbour”' }).click();
	await page.getByRole('menuitem', { name: 'Remove…' }).click();
	await dialog.getByRole('button', { name: 'Remove' }).click();
	await expect(page.getByRole('button', { name: 'Harbour', exact: true })).toBeHidden();
	expect(await harbour()).toBeUndefined();
});

test('a saved effect that draws with a gradient keeps it, and is named', async ({
	page,
	request
}) => {
	const saved = {
		name: 'Fjord',
		value: 'linear-gradient(90deg, rgb(0, 0, 255) 0%, rgb(0, 255, 0) 100%)'
	};
	const gradient = await (await request.post('/api/v2/gradients', { data: saved })).json();
	const recipes: { definition: { nodes: { params: Record<string, unknown> }[] } }[] = await read(
		request,
		'/api/v2/effect-recipes'
	);
	const { definition } = recipes.find(({ definition }) =>
		definition.nodes.some(({ params }) => 'gradient' in params)
	)!;
	definition.nodes.find(({ params }) => 'gradient' in params)!.params.gradient = gradient.id;
	const made = await request.post('/api/v2/effects', {
		data: { name: 'Northern sky', definition }
	});
	expect(made.ok()).toBe(true);
	const effect = await made.json();

	await page.goto('/#/colors');
	await page.getByRole('button', { name: 'Fjord', exact: true }).click();
	const dialog = page.getByRole('dialog');
	const uses = dialog.getByRole('list', { name: 'What uses it' }).getByRole('listitem');
	await expect(uses).toHaveText([/^Northern sky\s+a saved effect$/]);
	await dialog.getByRole('button', { name: 'Done' }).click();

	await page.getByRole('button', { name: 'More for “Fjord”' }).click();
	await page.getByRole('menuitem', { name: 'Remove…' }).click();
	await expect(uses).toHaveText([/^Northern sky/]);
	await expect(dialog.getByRole('button', { name: 'Remove' })).toBeDisabled();
	await dialog.getByRole('button', { name: 'Cancel' }).click();

	expect((await request.delete(`/api/v2/effects/${effect.id}`)).ok()).toBe(true);
	expect((await request.delete(`/api/v2/gradients/${gradient.id}`)).ok()).toBe(true);
});

test('make a gradient of your own from one of LedFx', async ({ page, request }) => {
	await page.goto('/#/colors');
	const ready = page.getByRole('region', { name: 'LedFx’s gradients' });
	await ready.getByRole('button', { name: 'Sunset' }).click();
	const dialog = page.getByRole('dialog', { name: 'New gradient' });
	await dialog.getByRole('textbox', { name: 'Name' }).fill('Late sunset');
	await dialog.getByRole('button', { name: 'Save' }).click();
	await expect(dialog).toBeHidden();
	const all: { id: string; name: string; value: string }[] = await read(
		request,
		'/api/v2/gradients'
	);
	const [sunset, own] = ['Sunset', 'Late sunset'].map((name) =>
		all.find((one) => one.name === name)!
	);
	expect(own!.value).toBe(sunset!.value);
	await request.delete(`/api/v2/gradients/${own!.id}`);
	// The next one doesn't begin with it.
	await page.getByRole('button', { name: 'New gradient' }).click();
	await expect(dialog.getByRole('slider')).toHaveCount(2);
});

test('the page says what to do when you have none yet', async ({ page }) => {
	// The shared LedFx has some of its own, which other tests need.
	await page.route(/\/api\/v2\/(colors|gradients)$/, async (route) => {
		const answer = await route.fetch();
		const all: { builtin: boolean }[] = await answer.json();
		await route.fulfill({ response: answer, json: all.filter(({ builtin }) => builtin) });
	});
	await page.goto('/#/colors');
	await expect(page.getByText('No colors of your own yet')).toBeVisible();
	await expect(page.getByText('No gradients of your own yet')).toBeVisible();
});

test('a gradient takes the colors of a picture', async ({ page, request }) => {
	await page.goto('/#/colors');
	await page.getByRole('button', { name: 'New gradient' }).click();
	const dialog = page.getByRole('dialog', { name: 'New gradient' });
	await dialog.getByRole('textbox', { name: 'Name' }).fill('Flame');
	await dialog.getByRole('button', { name: 'Take the colors of a picture…' }).click();
	const pictures = page.getByRole('dialog', { name: 'Choose a picture' });
	await expect(pictures.getByRole('button', { name: 'The effect’s own picture' })).toBeHidden();
	await pictures.getByRole('button', { name: 'Flame' }).click();
	await expect(pictures).toBeHidden();
	const styles = dialog.getByRole('group', { name: 'How strong the colors are' });
	await expect(styles.getByRole('button', { name: 'Vivid' })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	await styles.getByRole('button', { name: 'Strong' }).click();
	await dialog.getByRole('button', { name: 'Save' }).click();
	await expect(dialog).toBeHidden();
	const of = 'src=' + encodeURIComponent('builtin://flame.webp');
	const { led_max, led_safe } = await read(request, `/api/v2/images/gradients?${of}`);
	const all: { id: string; name: string; value: string }[] = await read(
		request,
		'/api/v2/gradients'
	);
	const { id, value } = all.find(({ name }) => name === 'Flame')!;
	/** LedFx writes them without spaces, the page with. */
	const colors = (css: string) => css.replaceAll(' ', '').match(/\d+,\d+,\d+/g);
	expect(colors(value)).toEqual(colors(led_max));
	expect(colors(value)).not.toEqual(colors(led_safe));
	await request.delete(`/api/v2/gradients/${id}`);
});

test('the colors of a picture that come after Cancel are let go', async ({ page }) => {
	let answer = () => {};
	await page.route('**/api/v2/images/gradients?*', async (route) => {
		await new Promise<void>((done) => (answer = done));
		await route.continue();
	});
	await page.goto('/#/colors');
	const make = page.getByRole('button', { name: 'New gradient' });
	const dialog = page.getByRole('dialog', { name: 'New gradient' });
	await make.click();
	const asked = page.waitForRequest('**/api/v2/images/gradients?*');
	await dialog.getByRole('button', { name: 'Take the colors of a picture…' }).click();
	await page.getByRole('button', { name: 'Flame' }).click();
	await asked;
	await dialog.getByRole('button', { name: 'Cancel' }).click();
	await expect(dialog).toBeHidden();
	const answered = page.waitForResponse('**/api/v2/images/gradients?*');
	answer();
	await (await answered).finished();
	await make.click();
	await expect(dialog.getByRole('slider')).toHaveCount(2); // red to blue, as at first
});
