// What an effect shows of others is changed where it is: the three effects that a Blender mixes, and the
// light that Radial bends.
import type { APIRequestContext, Page } from '@playwright/test';
import { faults } from './fixtures/faults';
import { DESK, expect, lights, PANEL, read, SHELF, test } from './fixtures/ledfx';
import { isLit, pixels } from './fixtures/pixels';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts, quoted, typeName } from './fixtures/names';

interface Effect {
	type: string;
	config: object;
	parts?: Record<string, Effect | null>;
}
const devices: string[] = [];
const before = new Map<string, Effect | null>();

async function add(request: APIRequestContext, type: string, config: object): Promise<string> {
	const answer = await request.post('/api/v2/devices', { data: { type, config } });
	expect(answer, await answer.text()).toBeOK();
	const { id, own_virtual_id } = await answer.json();
	devices.push(id);
	return own_virtual_id;
}

async function run(request: APIRequestContext, light: string, type: string, config: object = {}) {
	const url = `/api/v2/virtuals/${light}/effect`;
	expect(await request.put(url, { data: { type, config } })).toBeOK();
}
/** Without a part, it has none: LedFx would take those that it had last on this light. */
async function blend(request: APIRequestContext, parts: Record<string, Effect> = {}, on = PANEL) {
	const answer = await request.put(`/api/v2/virtuals/${on}/effect`, {
		data: { type: 'blender', config: {}, parts }
	});
	expect(answer, await answer.text()).toBeOK();
}
const showing = (light: string) => ({
	type: 'another_light',
	config: { virtual_id: light }
});
/** Radial on the panel, with a light without LEDs to bend. */
async function bend(request: APIRequestContext) {
	const clouds = await add(request, 'dummy', { name: 'Clouds', pixel_count: 64 });
	await run(request, clouds, 'rainbow');
	await run(request, PANEL, 'radial', { source_virtual: clouds });
	return clouds;
}
const effectOf = async (request: APIRequestContext, light: string) =>
	(await lights(request)).find(({ id }) => id === light)!.effect as Effect;

const settings = (page: Page) => page.getByRole('region', { name: m.light_page_settings() });
/** Of a part that the effect runs itself. */
const row = (page: Page, part: string) => settings(page).locator(`[data-part="${part}"]`);
/** Of what another light shows. */
const source = (page: Page) => row(page, 'source_virtual');
const back = (page: Page) =>
	page
		.getByRole('button', { name: m.light_page_back({ name: typeName('effect', 'blender') }) })
		.or(
			page.getByRole('button', { name: m.light_page_back({ name: typeName('effect', 'radial') }) })
		);

test.beforeEach(async ({ request }) => {
	for (const { id, effect } of await lights(request)) before.set(id, effect);
});
test.afterEach(async ({ request }) => {
	for (const light of [PANEL, SHELF, DESK]) {
		const effect = before.get(light);
		if (effect) await run(request, light, effect.type, effect.config);
		else await request.delete(`/api/v2/virtuals/${light}/effect`);
	}
	for (const id of devices.splice(0)) await request.delete(`/api/v2/devices/${id}`);
});

test('a Blender runs its mask itself, with the mix in sight', async ({ page, request }) => {
	await blend(request);
	const count = (await lights(request)).length;
	await page.goto('/#/');
	await page.getByRole('link', { name: 'Panel', exact: true }).click();
	const mask = row(page, 'mask');
	const own = m.part_row_own({ part: ledfxTexts.schemas_mask_title });
	await expect(mask).toHaveAccessibleName(`${own} ${m.part_row_choose()}`);
	expect(await faults(page)).toEqual([]);

	// From far down in the effects it leads back to where those for the mask begin.
	await page.evaluate(() => window.scrollTo(0, 3000));
	await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(500);
	await mask.click();
	const effects = page.getByRole('heading', {
		name: m.light_page_effects_for({ name: ledfxTexts.schemas_mask_title })
	});
	await expect(effects).toBeFocused();
	await expect(effects).toBeInViewport();
	await expect(page.getByRole('heading', { name: 'Panel', level: 1 })).toBeVisible();
	await expect(
		page.getByLabel(m.light_preview_label({ name: 'Panel' }), { exact: true })
	).toBeInViewport();
	await expect(
		page.getByRole('button', { name: typeName('effect', 'blender'), exact: true })
	).toBeHidden();
	await expect(settings(page).getByText(m.light_page_no_effect())).toBeVisible();
	expect(await faults(page)).toEqual([]);

	await page.getByRole('button', { name: typeName('effect', 'rainbow'), exact: true }).click();
	await expect(
		settings(page).getByRole('heading', { name: typeName('effect', 'rainbow'), exact: true })
	).toBeVisible();
	const brightness = settings(page).locator('[data-field="brightness"]').getByRole('spinbutton');
	await brightness.fill('40');
	await brightness.press('Enter');
	const partOf = async () => (await effectOf(request, PANEL)).parts!.mask;
	await expect.poll(partOf).toMatchObject({ type: 'rainbow', config: { brightness: 0.4 } });
	const picture = settings(page).getByLabel(
		m.light_preview_label({ name: ledfxTexts.schemas_mask_title }),
		{ exact: true }
	);
	await expect.poll(() => isLit(picture)).toBe(true);
	expect(await faults(page)).toEqual([]);

	const presets = settings(page).getByRole('region', { name: m.shared_presets() });
	const cascade = presets.getByRole('button', { name: 'Cascade', exact: true });
	await expect(cascade).toHaveAttribute('aria-pressed', 'false');
	await cascade.click();
	await expect(cascade).toHaveAttribute('aria-pressed', 'true');
	await expect.poll(partOf).not.toMatchObject({ config: { brightness: 0.4 } });

	await back(page).click();
	await expect(mask).toBeFocused();
	await expect(mask).toContainText(typeName('effect', 'rainbow'));
	expect((await lights(request)).length).toBe(count);

	// Back closes the part, as it closes a dialog.
	await mask.click();
	await expect(
		page.getByRole('heading', { name: ledfxTexts.schemas_mask_title, exact: true })
	).toBeFocused();
	await page.goBack();
	await expect(back(page)).toBeHidden();
	await expect(mask).toBeFocused();
	await expect(page).toHaveURL(new RegExp(`#/lights/${PANEL}$`));

	// Another effect on the light itself closes it too, and it doesn't open again by itself.
	await mask.click();
	await run(request, PANEL, 'rainbow');
	await expect(back(page)).toBeHidden();
	await blend(request);
	await expect(mask).toBeVisible();
	await expect(back(page)).toBeHidden();
});

test('a Blender becomes layers, and stays as it is until they are saved', async ({
	page,
	request
}) => {
	const parts = {
		mask: { type: 'texter2d', config: { text: 'Hi' } },
		foreground: { type: 'plasma2d', config: {} },
		background: { type: 'noise2d', config: { brightness: 0.5 } }
	};
	await blend(request, parts);
	await page.goto(`/#/lights/${PANEL}`);
	const turn = settings(page).getByRole('button', { name: m.turn_into_layers() });
	await turn.click();
	await expect(page.getByRole('heading', { name: m.effect_editor_new(), level: 1 })).toBeFocused();
	await expect(page.getByText(m.draft_bar_on({ light: 'Panel' }))).toBeVisible();
	await expect(page.getByText(m.editor_layout_not_saved(), { exact: true })).toBeVisible();
	expect(await faults(page)).toEqual([]);
	expect((await effectOf(request, PANEL)).type).toBe('blender');
	const count = (await read(request, '/api/v2/effects')).length;

	// Whoever leaves has the Blender as it was.
	await page.goBack();
	await expect(turn).toBeVisible();
	await expect.poll(() => read(request, '/api/v2/effect-drafts')).toEqual([]);
	expect(await effectOf(request, PANEL)).toMatchObject({ type: 'blender', parts });
	expect(await read(request, '/api/v2/effects')).toHaveLength(count);

	await turn.click();
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('textbox').fill('Was a Blender');
	await dialog.getByRole('button', { name: m.action_save(), exact: true }).click();
	await expect(page.getByText(m.effect_editor_runs({ light: 'Panel' }))).toBeVisible();
	const { type, config } = await effectOf(request, PANEL);
	expect(config).toHaveProperty('gradient'); // it takes new colors for all lights
	const { name, definition } = await read(request, `/api/v2/effects/${type}`);
	expect(name).toBe('Was a Blender');
	type Node = { type: string; params: { effect: Effect } };
	const shown = (definition.nodes as Node[]).filter((node) => node.type === 'effect');
	expect(shown.map(({ params }) => params.effect.type).sort()).toEqual([
		'noise2d',
		'plasma2d',
		'texter2d'
	]);
	await run(request, PANEL, 'rainbow');
	expect(await request.delete(`/api/v2/effects/${type}`)).toBeOK();
});

/** The name of its tile, among the effects. */
const offered = (page: Page, type: string) =>
	page.getByRole('button', { name: typeName('effect', type), exact: true });

for (const isChanged of [false, true]) {
	const which = isChanged ? 'changed' : 'the same';
	test(`layers of a Blender, ${which}, are still there after a reload, with the settings of its light`, async ({
		page,
		request
	}) => {
		const part = { type: 'plasma2d', config: {} };
		await blend(request, { mask: part, foreground: part, background: part });
		const own = { brightness: 0.4, flip: true, mirror: true };
		const url = `/api/v2/virtuals/${PANEL}/effect`;
		expect(await request.patch(url, { data: { config: own } })).toBeOK();
		await page.goto(`/#/lights/${PANEL}`);
		await settings(page).getByRole('button', { name: m.turn_into_layers() }).click();
		await expect(page.getByText(m.draft_bar_on({ light: 'Panel' }))).toBeVisible();
		const layers = page.locator('li[data-key]');
		await expect(layers).toHaveCount(2);
		const change = async () => {
			await page.getByRole('button', { name: m.layer_list_add() }).click();
			await page.getByRole('menuitem', { name: ledfxTexts.schemas_node_waves_name }).click();
		};
		if (isChanged) await change();
		await expect(layers).toHaveCount(isChanged ? 3 : 2);

		page.on('dialog', (native) => void native.accept());
		await page.reload();
		await expect(layers).toHaveCount(isChanged ? 3 : 2);
		if (isChanged) await change(); // before it is on the light again
		await run(request, PANEL, 'rainbow', { brightness: 0.9 }); // such as by a playlist
		await page.getByRole('button', { name: m.draft_bar_show({ light: 'Panel' }) }).click();
		await expect(page.getByText(m.draft_bar_on({ light: 'Panel' }))).toBeVisible();
		await page.getByRole('button', { name: m.action_save(), exact: true }).click();
		const dialog = page.getByRole('dialog');
		await dialog.getByRole('textbox').fill('Once a Blender');
		await dialog.getByRole('button', { name: m.action_save(), exact: true }).click();
		await expect(settings(page).getByRole('heading', { name: 'Once a Blender' })).toBeVisible();
		const { type, config } = await effectOf(request, PANEL);
		expect(config).toMatchObject(own); // those of the Blender

		// The light still offers the Blender, as it was.
		await offered(page, 'blender').click();
		await expect(row(page, 'mask')).toContainText(typeName('effect', 'plasma2d'));
		expect(await effectOf(request, PANEL)).toMatchObject({ type: 'blender', config: own });
		expect(await request.delete(`/api/v2/effects/${type}`)).toBeOK();

		// A new one has nothing of it.
		await page.goto(`/#/effect-editor/${PANEL}`);
		await expect(page.getByText(m.layer_list_empty())).toBeVisible();
	});
}

test('a Blender as layers shows the same picture, also with a background that it left out', async ({
	page,
	request
}) => {
	// Nothing in it moves.
	const still = { speed_option_1: 0, multiplier: 0, background_mode: 'additive' };
	const word = (text: string, color: string, background: string) => ({
		type: 'texter2d',
		config: { ...still, text, text_color: color, background_color: background }
	});
	await blend(request, {
		mask: word('I', '#ffffff', '#606060'),
		foreground: word('H', '#ff0000', '#004000'),
		background: word('O', '#0000ff', '#404000')
	});
	// What every effect has is the light's own, so it stays.
	const own = { brightness: 0.5, flip: true, mirror: true };
	const url = `/api/v2/virtuals/${PANEL}/effect`;
	expect(await request.patch(url, { data: { config: own } })).toBeOK();
	await expect.poll(async () => (await effectOf(request, PANEL)).config).toMatchObject(own);
	await page.goto(`/#/lights/${PANEL}`);
	const preview = page.getByLabel(m.light_preview_label({ name: 'Panel' }), { exact: true });
	await expect.poll(() => isLit(preview)).toBe(true);
	await page.waitForTimeout(1000); // the change from the effect before is over
	const before = await pixels(preview);

	await settings(page).getByRole('button', { name: m.turn_into_layers() }).click();
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('textbox').fill('Same picture');
	await dialog.getByRole('button', { name: m.action_save(), exact: true }).click();
	await expect(settings(page).getByRole('heading', { name: 'Same picture' })).toBeVisible();
	await expect.poll(() => pixels(preview)).toBe(before);

	const { type, config } = await effectOf(request, PANEL);
	expect(config).toMatchObject(own);
	await run(request, PANEL, 'rainbow');
	expect(await request.delete(`/api/v2/effects/${type}`)).toBeOK();
});

test('work on a new effect is not lost when a Blender becomes layers', async ({
	page,
	context,
	request
}) => {
	const still = { type: 'rainbow', config: {} };
	await blend(request, { mask: still, foreground: still, background: still });
	const waves = ledfxTexts.schemas_node_waves_name;
	await page.goto(`/#/effect-editor/${PANEL}`);
	await page.getByRole('button', { name: m.layer_list_add() }).click();
	await page.getByRole('menuitem', { name: waves }).click();
	await expect(page.getByText(m.editor_layout_not_saved(), { exact: true })).toBeVisible();
	await page.close(); // as a phone does, without asking

	const second = await context.newPage();
	const back = second.getByText(m.effect_editor_unsaved_back({ name: m.effect_editor_new() }));
	await second.goto(`/#/lights/${PANEL}`);
	await settings(second).getByRole('button', { name: m.turn_into_layers() }).click();
	await expect(second.getByText(m.draft_bar_on({ light: 'Panel' }))).toBeVisible();
	await expect(back).toBeHidden();
	await second.goBack();
	await expect(settings(second)).toBeVisible();
	await second.goto(`/#/effect-editor/${PANEL}`);
	await expect(back).toBeVisible();
	await expect(
		second.getByRole('region', { name: m.editor_layout_settings({ name: waves }) })
	).toBeVisible();
});

test('work on the layers of one Blender is still there after another became layers', async ({
	page,
	context,
	request
}) => {
	const still = { type: 'rainbow', config: {} };
	const parts = { mask: still, foreground: still, background: still };
	await blend(request, parts);
	await blend(request, parts, SHELF);
	const turn = async (on: Page, light: string, name: string) => {
		await on.goto(`/#/lights/${light}`);
		await settings(on).getByRole('button', { name: m.turn_into_layers() }).click();
		await expect(on.getByText(m.draft_bar_on({ light: name }))).toBeVisible();
	};
	await turn(page, PANEL, 'Panel');
	await page.getByRole('button', { name: m.layer_list_add() }).click();
	await page.getByRole('menuitem', { name: ledfxTexts.schemas_node_waves_name }).click();
	await expect(page.locator('li[data-key]')).toHaveCount(3);
	await page.close(); // as a phone does, without asking

	const second = await context.newPage();
	const layers = second.locator('li[data-key]');
	await turn(second, SHELF, 'Shelf strip');
	await expect(layers).toHaveCount(2);
	await second.goBack();
	await expect(settings(second)).toBeVisible();
	await turn(second, PANEL, 'Panel');
	await expect(
		second.getByText(m.effect_editor_unsaved_back({ name: m.effect_editor_new() }))
	).toBeVisible();
	await expect(layers).toHaveCount(3);
	await second.getByRole('button', { name: /^Undo/ }).click();
	await expect(layers).toHaveCount(2); // as the Blender is
});

test('a Blender with something that can’t be a layer says so', async ({ page, request }) => {
	await blend(request, {
		mask: { type: 'rainbow', config: {} },
		foreground: { type: 'rainbow', config: {} },
		background: showing(SHELF)
	});
	await page.goto(`/#/lights/${PANEL}`);
	const why = m.turn_into_layers_not({ effect: typeName('effect_part', 'another_light') });
	await expect(settings(page).getByText(why)).toBeVisible();
	await expect(settings(page).getByRole('button', { name: m.turn_into_layers() })).toBeHidden();
	expect(await faults(page)).toEqual([]);
});

test('a light that had no Blender doesn’t offer one, and a search leads on', async ({
	page,
	request
}) => {
	await run(request, PANEL, 'rainbow');
	await request.delete(`/api/v2/virtuals/${PANEL}/effect-history/blender`);
	await page.goto(`/#/lights/${PANEL}`);
	const search = page.getByRole('searchbox', { name: m.effect_picker_search() });
	await expect(offered(page, 'plasma2d')).toBeVisible();
	await expect(offered(page, 'blender')).toBeHidden();

	const recipes: { id: string; name: string }[] = await read(request, '/api/v2/effect-recipes');
	const { name } = recipes.find(({ id }) => id === 'blend-two-effects')!;
	const card = page.getByRole('button').filter({ hasText: name });
	for (const words of [name, 'mix', 'two effects', 'blender']) {
		await search.fill(words);
		await expect(card).toBeVisible();
	}
	await card.focus();
	await page.keyboard.press('Enter');
	await expect(settings(page).getByRole('heading', { name, exact: true })).toBeVisible();
	await expect(card).toBeFocused();
	const { type } = await effectOf(request, PANEL);
	expect(await read(request, `/api/v2/effects/${type}`)).toMatchObject({ name });
	expect(await faults(page)).toEqual([]);
	await run(request, PANEL, 'rainbow');
	expect(await request.delete(`/api/v2/effects/${type}`)).toBeOK();
});

test('a second press doesn’t copy “Blend two effects” twice, whatever is chosen meanwhile', async ({
	page,
	request
}) => {
	await run(request, PANEL, 'rainbow');
	await request.delete(`/api/v2/virtuals/${PANEL}/effect-history/blender`);
	const answer = Promise.withResolvers<void>();
	let copies = 0;
	await page.route('**/api/v2/effects', async (route) => {
		if (route.request().method() !== 'POST') return route.fallback();
		copies += 1;
		await answer.promise;
		await route.continue();
	});
	await page.goto(`/#/lights/${PANEL}`);
	const recipes: { id: string; name: string }[] = await read(request, '/api/v2/effect-recipes');
	const { name } = recipes.find(({ id }) => id === 'blend-two-effects')!;
	const search = page.getByRole('searchbox', { name: m.effect_picker_search() });
	const card = page.getByRole('button').filter({ hasText: name });
	await search.fill('mix');
	await card.click();
	await expect.poll(() => copies).toBe(1);
	await search.fill('plasma');
	await offered(page, 'plasma2d').click();
	await expect(offered(page, 'plasma2d')).toHaveAttribute('aria-busy', 'false');
	await expect(offered(page, 'plasma2d')).toHaveAttribute('aria-pressed', 'true');
	await search.fill('mix');
	await card.click();
	answer.resolve();
	await expect(settings(page).getByRole('heading', { name, exact: true })).toBeVisible();
	expect(copies).toBe(1);
	const { type } = await effectOf(request, PANEL);
	await run(request, PANEL, 'rainbow');
	expect(await request.delete(`/api/v2/effects/${type}`)).toBeOK();
});

test('whoever tries another effect finds their Blender again', async ({ page, request }) => {
	await blend(request);
	await page.goto(`/#/lights/${PANEL}`);
	await offered(page, 'rainbow').click();
	await expect(offered(page, 'rainbow')).toHaveAttribute('aria-pressed', 'true');
	await expect(offered(page, 'blender')).toBeVisible();
	await page.goto('/#/');
	await page.reload();
	await page.getByRole('link', { name: 'Panel', exact: true }).click();
	await expect(offered(page, 'blender')).toBeVisible();

	// On another light too, once they have a preset of their own for it.
	await request.delete(`/api/v2/virtuals/${SHELF}/effect-history/blender`);
	await page.goto(`/#/lights/${SHELF}`);
	await expect(offered(page, 'rainbow')).toBeVisible();
	await expect(offered(page, 'blender')).toBeHidden();
	await blend(request);
	const answer = await request.post(`/api/v2/virtuals/${PANEL}/save-preset`, {
		data: { name: 'My mix', type: 'blender' }
	});
	expect(answer, await answer.text()).toBeOK();
	await expect(offered(page, 'blender')).toBeVisible();
	const { id } = await answer.json();
	expect(await request.delete(`/api/v2/effects/blender/presets/${id}`)).toBeOK();
});

test('the effects don’t wait for LedFx to tell what a light had, and don’t move then', async ({
	page,
	request
}) => {
	await blend(request);
	await run(request, PANEL, 'rainbow');
	const answer = Promise.withResolvers<void>();
	await page.route('**/effect-history', async (route) => {
		await answer.promise;
		await route.continue();
	});
	await page.goto(`/#/lights/${PANEL}`);
	const tiles = page
		.getByRole('region', { name: m.shared_effects() })
		.locator('button[aria-pressed]');
	await expect(offered(page, 'plasma2d')).toBeVisible();
	const placesOf = () =>
		tiles.evaluateAll((all) =>
			all.map((each) => {
				const { x, y } = each.getBoundingClientRect();
				return [each.textContent, x, y];
			})
		);
	const before = await placesOf();
	expect(before.length).toBeGreaterThan(50);
	await expect(offered(page, 'blender')).toBeHidden();
	answer.resolve();
	await expect(offered(page, 'blender')).toBeVisible();
	expect((await placesOf()).slice(0, before.length)).toEqual(before);
});

test('the effects are there also when LedFx never tells what a light had', async ({
	page,
	request
}) => {
	await run(request, PANEL, 'rainbow');
	let asked = 0;
	for (const path of ['**/effect-history', '**/effects/blender/presets*'])
		await page.route(path, () => void (asked += 1));
	await page.route('**/effect-recipes*', (route) => route.fulfill({ status: 500, json: {} }));
	await page.goto(`/#/lights/${PANEL}`);
	await offered(page, 'plasma2d').click();
	await expect.poll(async () => (await effectOf(request, PANEL)).type).toBe('plasma2d');
	expect(asked).toBe(2);
});

test('a part of a Blender can show another light', async ({ page, request }) => {
	await blend(request);
	await page.goto(`/#/lights/${PANEL}`);
	const tile = page.getByRole('button', {
		name: typeName('effect_part', 'another_light'),
		exact: true
	});
	await expect(row(page, 'mask')).toBeVisible();
	await expect(tile).toBeHidden(); // no light can run it
	await row(page, 'mask').click();
	await page.getByRole('searchbox', { name: m.effect_picker_search() }).fill('mirror');
	await tile.click();
	await expect(settings(page).locator('[data-field="virtual_id"]')).toBeVisible();
	await expect(settings(page).getByRole('region', { name: m.shared_presets() })).toBeHidden();
	expect(await faults(page)).toEqual([]);
	await back(page).click();
	await expect(row(page, 'mask')).toContainText(m.part_row_no_light());
	await row(page, 'mask').click();

	await settings(page).locator('[data-field="virtual_id"]').getByRole('combobox').click();
	await expect(page.getByRole('option', { name: 'Panel', exact: true })).toBeHidden();
	await page.getByRole('option', { name: /^Shelf/ }).click();
	const shelf = row(page, 'virtual_id');
	await expect(shelf).toBeVisible();
	await expect(
		settings(page).getByRole('button', {
			name: m.field_row_reset({ label: m.choose_light_label() })
		})
	).toBeHidden();
	await expect
		.poll(async () => (await effectOf(request, PANEL)).parts!.mask)
		.toMatchObject(showing(SHELF));
	await back(page).click();
	await expect(row(page, 'mask')).toContainText('Shelf strip');

	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: false } });
	try {
		await expect(row(page, 'mask')).toContainText(m.part_row_shows_off({ name: 'Shelf strip' }));
	} finally {
		await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: true } });
	}
	const dark = await add(request, 'dummy', { name: 'Dark strip', pixel_count: 30 });
	await blend(request, { mask: showing(dark) });
	await expect(row(page, 'mask')).toContainText(m.part_row_shows_nothing({ name: 'Dark strip' }));
	await blend(request, { mask: showing(SHELF) });
	await expect(row(page, 'mask')).toContainText('Shelf strip'); // else it still leads to the other
	await row(page, 'mask').click();
	await shelf.click();
	await expect(page).toHaveURL(new RegExp(`#/lights/${SHELF}$`));
});

test('changes what the light shows that an effect takes from', async ({ page, request }) => {
	const clouds = await bend(request);
	await page.goto(`/#/lights/${PANEL}`);
	const part = ledfxTexts.schemas_source_virtual_title;
	await expect(source(page)).toContainText(m.part_row_from({ part, light: 'Clouds' }));
	await expect(source(page)).toContainText(typeName('effect', 'rainbow'));
	await source(page).click();
	await expect(
		page.getByRole('heading', { name: ledfxTexts.schemas_source_virtual_title, exact: true })
	).toBeFocused();
	await expect(
		page.getByRole('heading', { name: m.light_page_effects_for({ name: 'Clouds' }) })
	).toBeVisible();
	await expect(
		page.getByLabel(m.light_preview_label({ name: 'Panel' }), { exact: true })
	).toBeVisible();
	expect(await faults(page)).toEqual([]);

	await page.getByRole('button', { name: typeName('effect', 'energy'), exact: true }).click();
	await expect(
		settings(page).getByRole('heading', { name: typeName('effect', 'energy'), exact: true })
	).toBeVisible();
	expect((await effectOf(request, clouds)).type).toBe('energy');
	expect(await effectOf(request, PANEL)).toMatchObject({ config: { source_virtual: clouds } });
	await back(page).click();
	await expect(source(page)).toBeFocused();
	await expect(source(page)).toContainText(typeName('effect', 'energy'));
});

test('says where else a change shows, and that a light is off', async ({ page, request }) => {
	const clouds = await bend(request);
	await blend(request, { mask: showing(clouds) }, DESK);
	await page.goto(`/#/lights/${PANEL}`);
	await expect(source(page)).toContainText(m.part_row_shared({ count: 1, names: quoted('Desk') }));
	await source(page).click();
	await expect(settings(page)).toContainText(
		m.part_head_shared({ count: 1, names: quoted('Desk') })
	);
	await expect(settings(page)).not.toContainText(m.part_head_leds({ name: 'Clouds' }));
	await back(page).click();

	await request.patch(`/api/v2/virtuals/${clouds}`, { data: { active: false } });
	await expect(source(page)).toContainText(m.part_row_off());
	await source(page).click();
	await settings(page)
		.getByRole('switch', { name: /Clouds/ })
		.click();
	await back(page).click();
	await expect(source(page)).not.toContainText(m.shared_off());

	const strip = { name: 'Window strip', ip_address: '127.0.0.1', pixel_count: 30 };
	const window = await add(request, 'udp', strip);
	await run(request, window, 'rainbow');
	await run(request, PANEL, 'radial', { source_virtual: window });
	await expect(source(page)).toContainText(m.part_row_leds());
	await source(page).click();
	await expect(settings(page)).toContainText(m.part_head_leds({ name: 'Window strip' }));
});

test('opens the light that was just chosen, also before LedFx has it', async ({
	page,
	request
}) => {
	await bend(request);
	await page.goto(`/#/lights/${PANEL}`);
	await expect(source(page)).toContainText(typeName('effect', 'rainbow'));
	const first = Promise.withResolvers<void>();
	await page.route('**/api/v2/virtuals/*/effect', async (route) => {
		await first.promise;
		await route.continue();
	});
	const choice = settings(page).locator('[data-field="source_virtual"]').getByRole('combobox');
	await choice.click();
	await page.getByRole('option', { name: /^Shelf/ }).click();
	await source(page).click();
	expect(
		await page.getByRole('heading', { name: m.light_page_effects_for({ name: 'Clouds' }) }).count()
	).toBe(0);
	first.resolve();
	await expect(
		page.getByRole('heading', { name: m.light_page_effects_for({ name: 'Shelf strip' }) })
	).toBeVisible();
	await back(page).click();

	// One that LedFx refuses isn't opened, and neither is the one before in its place.
	const second = Promise.withResolvers<void>();
	await page.route('**/api/v2/virtuals/*/effect', async (route) => {
		await second.promise;
		await route.fulfill({
			status: 422,
			json: {
				title: 'Validation failed',
				status: 422,
				detail: '1 invalid value(s)',
				errors: [
					{ loc: ['body', 'config', 'source_virtual'], msg: 'No such light', type: 'validation' }
				]
			}
		});
	});
	await choice.click();
	await page.getByRole('option', { name: /^Desk/ }).click();
	await source(page).click();
	second.resolve();
	await expect(settings(page).getByText('No such light')).toBeVisible();
	await expect(back(page)).toBeHidden();
	// The one that LedFx still has opens as before.
	await expect(source(page)).toHaveAccessibleName(/Shelf strip/);
	await source(page).click();
	await expect(
		page.getByRole('heading', { name: m.light_page_effects_for({ name: 'Shelf strip' }) })
	).toBeVisible();
});

test('while the previews are paused, another light has no picture of the one before', async ({
	page,
	request
}) => {
	await bend(request);
	await page.goto(`/#/lights/${PANEL}`);
	const picture = source(page).getByTestId('preview');
	await expect.poll(() => isLit(picture)).toBe(true);
	await page.getByRole('button', { name: m.app_shell_pause_previews() }).click();
	await expect(source(page)).not.toContainText(m.light_preview_paused());
	await settings(page).locator('[data-field="source_virtual"]').getByRole('combobox').click();
	await page.getByRole('option', { name: /^Shelf/ }).click();
	await expect(source(page)).toContainText(m.light_preview_paused());
	expect(await isLit(picture)).toBe(false);
});

test('a change of a part that comes too late is refused', async ({ page, request }) => {
	await blend(request, { mask: { type: 'rainbow', config: {} } });
	await page.goto(`/#/lights/${PANEL}`);
	await row(page, 'mask').click();
	const change = Promise.withResolvers<void>();
	await page.route('**/effect/parts/mask', async (route) => {
		await change.promise;
		await route.continue();
	});
	const sent = page.waitForRequest('**/effect/parts/mask');
	const brightness = settings(page).locator('[data-field="brightness"]').getByRole('spinbutton');
	await brightness.fill('40');
	await brightness.press('Enter');
	await sent;
	await run(request, PANEL, 'energy');
	await expect(back(page)).toBeHidden();
	const answer = page.waitForResponse('**/effect/parts/mask');
	change.resolve();
	expect((await answer).ok()).toBe(false);
	const said = m.effect_settings_not_made({ light: 'Panel', effect: 'Energy' });
	await expect(page.getByText(said)).toBeVisible();
	expect(await effectOf(request, PANEL)).toMatchObject({
		type: 'energy',
		config: { brightness: 1 }
	});
});

test('a part of a part is changed on the page of its light', async ({ page, request }) => {
	await blend(request);
	await run(request, DESK, 'radial', { source_virtual: PANEL });
	await page.goto(`/#/lights/${DESK}`);
	await source(page).click();
	await row(page, 'mask').click();
	await expect(page).toHaveURL(new RegExp(`#/lights/${PANEL}$`));
});

test.describe('on a phone', () => {
	test.use({ viewport: { width: 390, height: 844 } });
	const showSettings = (page: Page) =>
		page
			.getByRole('group', { name: m.light_page_show() })
			.getByRole('button', { name: m.light_page_settings() })
			.click();

	test('the mix, the way back and the part stay in sight', async ({ page, request }) => {
		await blend(request, { background: { type: 'plasma2d', config: {} } });
		await page.goto(`/#/lights/${PANEL}`);
		await showSettings(page);
		await row(page, 'background').click();
		await page.mouse.wheel(0, 600);
		await expect(back(page)).toBeInViewport();
		await expect(
			page.getByLabel(m.light_preview_label({ name: 'Panel' }), { exact: true })
		).toBeInViewport();
		expect(await faults(page)).toEqual([]);
		await back(page).click();
		await expect(row(page, 'background')).toBeFocused();
		await expect(row(page, 'background')).toBeInViewport({ ratio: 1 });
	});

	test('Back from a part leaves its row in sight', async ({ page, request }) => {
		await blend(request, { background: { type: 'plasma2d', config: {} } });
		await page.goto('/#/');
		await page.getByRole('link', { name: 'Panel', exact: true }).click();
		await showSettings(page);
		await row(page, 'background').click();
		await expect(back(page)).toBeVisible();
		await page.mouse.wheel(0, 600);
		await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(300);
		await page.goBack();
		await expect(row(page, 'background')).toBeFocused();
		// The browser puts its own scroll position back a moment later.
		await page.waitForTimeout(500);
		const at = (await row(page, 'background').boundingBox())!;
		const bar = (await page.getByRole('navigation').boundingBox())!;
		const preview = page.getByLabel(m.light_preview_label({ name: 'Panel' }), { exact: true });
		const picture = (await preview.boundingBox())!;
		expect(at.y).toBeGreaterThan(picture.y + picture.height);
		expect(at.y + at.height).toBeLessThan(bar.y);
	});

	test('a part without an effect shows the effects first', async ({ page, request }) => {
		await blend(request);
		await page.goto(`/#/lights/${PANEL}`);
		await showSettings(page);
		await row(page, 'foreground').click();
		await expect(
			page.getByRole('heading', {
				name: m.light_page_effects_for({ name: ledfxTexts.schemas_foreground_title })
			})
		).toBeFocused();
		await page.getByRole('button', { name: typeName('effect', 'rainbow'), exact: true }).click();
		await expect(
			settings(page).getByRole('heading', { name: typeName('effect', 'rainbow'), exact: true })
		).toBeVisible();
		expect(await faults(page)).toEqual([]);
		await back(page).click();
		await expect(row(page, 'foreground')).toBeFocused();
	});
});
