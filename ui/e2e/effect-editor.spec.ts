import type { APIRequestContext, Locator, Page } from '@playwright/test';
import { faults } from './fixtures/faults';
import { DESK, expect, lights, read, SHELF, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts, typeName } from './fixtures/names';

const drafts = (request: APIRequestContext) => read(request, '/api/v2/effect-drafts');
const light = async (request: APIRequestContext, id: string) =>
	(await lights(request)).find((each) => each.id === id)!;
const run = (request: APIRequestContext, id: string, type: string) =>
	request.put(`/api/v2/virtuals/${id}/effect`, { data: { type } });
/** From an address, so the light doesn't show it until somebody asks for that. */
async function open(page: Page, light = 'Shelf strip', id = SHELF) {
	await page.goto(`/#/effect-editor/${id}/${mine}`);
	await page.getByRole('button', { name: m.draft_bar_show({ light }) }).click();
	await expect(page.getByText(m.draft_bar_on({ light }))).toBeVisible();
}
/** Saves it from somewhere else, with this for the width of the waves. */
async function saveElsewhere(request: APIRequestContext, width: number) {
	const { name, definition } = await read(request, `/api/v2/effects/${mine}`);
	const node = definition.nodes.find(({ type }: { type: string }) => type === 'waves');
	node.params.width = width;
	const data = { name, definition };
	expect(await request.put(`/api/v2/effects/${mine}`, { data })).toBeOK();
}
/** How many colors a live preview has now. */
const colorsIn = (preview: Locator) =>
	preview.evaluate((canvas: HTMLCanvasElement) => {
		const { width, height } = canvas;
		const { data } = canvas.getContext('2d')!.getImageData(0, 0, width, height);
		return new Set(Array.from({ length: width }, (_, x) => data.slice(x * 4, x * 4 + 3).join()))
			.size;
	});
const undo = (page: Page) => page.getByRole('button').filter({ hasText: m.action_undo() });

const WAVES = ledfxTexts.schemas_node_waves_name;
const SPARKS = ledfxTexts.schemas_node_sparks_name;
const WIDTH = ledfxTexts.schemas_node_waves_width_title;
const COLORS = ledfxTexts.schemas_node_waves_gradient_title;
const CUTOFF = ledfxTexts.schemas_mask_cutoff_title;

let mine: string;
/** What the saved effect calls its layer, its speed and where that is set on a light. */
let layer: string;
let speedDial: { id: string; label: string };
/** What is saved, by the type of its node. */
async function saved(request: APIRequestContext, id = mine) {
	const { definition } = await read(request, `/api/v2/effects/${id}`);
	const nodes: { type: string; params?: Record<string, unknown> }[] = definition.nodes;
	return Object.fromEntries(nodes.map(({ type, params }) => [type, params]));
}

test.beforeEach(async ({ request }) => {
	const recipes = await read(request, '/api/v2/effect-recipes');
	const { definition } = recipes.find(({ id }: { id: string }) => id === 'bass-wave');
	layer = definition.nodes.find(({ type }: { type: string }) => type === 'waves').name;
	speedDial = definition.dials.find(({ param }: { param: string }) => param === 'speed');
	const data = { name: 'Mine', definition };
	const made = await (await request.post('/api/v2/effects', { data })).json();
	mine = made.id;
	await run(request, SHELF, mine);
});
test.afterEach(async ({ request }) => {
	for (const { id } of await drafts(request)) await request.delete(`/api/v2/effect-drafts/${id}`);
	await run(request, SHELF, 'rainbow');
	await request.delete(`/api/v2/virtuals/${DESK}/effect`);
	for (const { id, builtin } of await read(request, '/api/v2/effects')) {
		if (!builtin) expect(await request.delete(`/api/v2/effects/${id}`)).toBeOK();
	}
});

test('change the layers of an effect while its light shows it, and save that', async ({
	page,
	context,
	request
}) => {
	const lostTrack: string[] = [];
	page.on('response', (answer) => {
		if (answer.status() === 404) lostTrack.push(answer.url());
	});
	await page.goto(`/#/lights/${SHELF}`);
	await page.getByRole('link', { name: m.own_effect_layers() }).click();
	await expect(page.getByRole('heading', { name: 'Mine', level: 1 })).toBeFocused();
	await expect(page.getByText(m.draft_bar_on({ light: 'Shelf strip' }))).toBeVisible();
	await expect(page.getByRole('button', { name: m.action_save(), exact: true })).toBeDisabled();

	// Somebody else sees it on the light, whose own effect stays what it is.
	const elsewhere = await context.newPage();
	await elsewhere.goto(`/#/lights/${SHELF}`);
	await expect(elsewhere.getByText(m.draft_note_about())).toBeVisible();
	expect((await light(request, SHELF)).effect?.type).toBe(mine);

	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	await page.getByRole('button', { name: m.layer_list_add() }).click();
	await page.getByRole('menuitem', { name: SPARKS }).click();
	const settings = page.getByRole('region', { name: m.editor_layout_settings({ name: SPARKS }) });
	const steady = settings.locator('[data-field="rate"]').getByRole('spinbutton');
	await steady.fill('0.5');
	await steady.press('Tab');
	const drawn = async () => JSON.stringify((await drafts(request))[0]?.definition);
	await expect.poll(drawn).toContain('"rate":0.5');

	// Undo takes back one thing at a time, and says which.
	await expect(undo(page)).toHaveAccessibleName(
		m.editor_layout_undo_what({
			what: m.stack_label_with_layer({
				setting: ledfxTexts.schemas_rate_title,
				layer: SPARKS
			})
		})
	);
	await undo(page).click();
	await expect(undo(page)).toHaveAccessibleName(
		m.editor_layout_undo_what({ what: m.editor_layout_change_add({ name: SPARKS }) })
	);
	await page.getByRole('button').filter({ hasText: m.action_redo() }).click();
	await expect(steady).toHaveValue('0.5');

	// Nothing is lost without asking, nor saved without being told to.
	expect(await saved(request)).not.toHaveProperty('sparks');
	await page.getByRole('link', { name: 'Shelf strip' }).click();
	await page.getByRole('dialog').getByRole('button', { name: m.leave_dialog_stay() }).click();
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
	await expect(page.getByText(m.effect_editor_runs({ light: 'Shelf strip' }))).toBeVisible();
	expect((await saved(request)).sparks).toMatchObject({ rate: 0.5 });
	await expect(elsewhere.getByText(m.draft_note_about())).toBeHidden();
	expect(await drafts(request)).toEqual([]);
	expect(lostTrack).toEqual([]); // it doesn’t ask for what it ended itself
});

test('an effect is made from nothing, and nothing is saved before it has a name', async ({
	page,
	request
}) => {
	const own = async () =>
		(await read(request, '/api/v2/effects')).filter(
			({ builtin }: { builtin: boolean }) => !builtin
		);
	await page.goto('/#/own-effects');
	await page.getByRole('button', { name: m.recipe_gallery_blank() }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('combobox', { name: m.choose_light_label() }).click();
	await page.getByRole('option', { name: 'Shelf strip' }).click();
	await dialog.getByRole('button', { name: m.own_effects_blank_action() }).click();
	await expect(page.getByRole('heading', { name: m.effect_editor_new(), level: 1 })).toBeVisible();
	await expect(page.getByText(m.draft_bar_dark({ light: 'Shelf strip' }))).toBeVisible();
	const save = page.getByRole('button', { name: m.action_save(), exact: true });
	await expect(save).toBeDisabled();

	await page.getByRole('button', { name: m.layer_list_add() }).click();
	await page.getByRole('menuitem', { name: WAVES }).click();
	const preview = page.getByLabel(m.light_preview_label({ name: 'Shelf strip' }));
	await expect.poll(() => colorsIn(preview)).toBeGreaterThan(5);
	expect(await own()).toHaveLength(1); // the one of every test
	expect((await light(request, SHELF)).effect?.type).toBe(mine);

	// A reload keeps it, and leaves the light alone.
	page.on('dialog', (native) => void native.accept());
	await page.reload();
	await expect(
		page.getByText(m.effect_editor_unsaved_back({ name: m.effect_editor_new() }))
	).toBeVisible();
	await expect(page.getByText(m.draft_bar_not_shown({ light: 'Shelf strip' }))).toBeVisible();
	await page.getByRole('button', { name: m.draft_bar_show({ light: 'Shelf strip' }) }).click();
	await expect(page.getByText(m.draft_bar_on({ light: 'Shelf strip' }))).toBeVisible();

	await save.click();
	const name = page.getByRole('dialog').getByRole('textbox', { name: m.shared_name() });
	await expect(name).toHaveValue(m.effect_editor_new());
	await name.fill('Ripples');
	await name.press('Enter');
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
	const made = (await own()).find(({ name }: { name: string }) => name === 'Ripples');
	expect(Object.keys(await saved(request, made.id))).toContain('waves');
	await expect.poll(async () => (await light(request, SHELF)).effect?.type).toBe(made.id);

	// The next one starts from nothing again.
	await page.goto(`/#/effect-editor/${SHELF}`);
	await expect(page.getByText(m.layer_list_empty())).toBeVisible();
	await expect(
		page.getByText(m.effect_editor_unsaved_back({ name: m.effect_editor_new() }))
	).toBeHidden();
});

test('a mask gets hard edges, and a light can set where they are', async ({ page, request }) => {
	await page.goto(`/#/effect-editor/${SHELF}`);
	await page.getByRole('button', { name: m.layer_list_add() }).click();
	await page.getByRole('menuitem', { name: WAVES }).click();
	const settings = page.getByRole('region', { name: m.editor_layout_settings({ name: WAVES }) });
	const cutoff = settings.locator('[data-field="mask_cutoff"]').getByRole('spinbutton');
	const button = page.getByRole('button', { name: m.editor_layout_dials() });
	const dialog = page.getByRole('dialog', { name: m.dial_picker_title() });
	const choice = dialog.getByRole('checkbox', { name: new RegExp(`^${CUTOFF}`) });
	await expect(cutoff).toBeHidden();
	await button.click();
	await expect(dialog).toBeVisible();
	await expect(choice).toBeHidden();
	await page.keyboard.press('Escape');

	await settings.getByRole('combobox', { name: m.layer_settings_mask() }).click();
	await page.getByRole('option', { name: ledfxTexts.schemas_node_shape_name }).click();
	await cutoff.fill('40');
	await cutoff.press('Tab');
	await button.click();
	await choice.click();
	await dialog.getByRole('button', { name: m.action_done() }).click();
	await page.getByRole('button', { name: m.draft_bar_show({ light: 'Shelf strip' }) }).click();
	await expect(page.getByText(m.draft_bar_on({ light: 'Shelf strip' }))).toBeVisible();
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await page.getByRole('dialog').getByRole('button', { name: m.action_save() }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));

	const made = (await light(request, SHELF)).effect!.type;
	expect((await saved(request, made)).layer).toMatchObject({ mask_cutoff: 0.4 });
	const { definition } = await read(request, `/api/v2/effects/${made}`);
	const dial = page.locator(`[data-field="${definition.dials[0].id}"]`);
	await expect(dial.getByRole('spinbutton')).toHaveValue('40');
});

test('chooses which settings every light offers', async ({ page, request }) => {
	await page.goto(`/#/effect-editor/${SHELF}`);
	const add = async (name: string) => {
		await page.getByRole('button', { name: m.layer_list_add() }).click();
		await page.getByRole('menuitem', { name }).click();
	};
	await add(WAVES);
	await add(WAVES);
	const second = m.stack_layer_numbered({ name: WAVES, number: 2 });
	const button = page.getByRole('button', { name: m.editor_layout_dials() });
	const none = page.getByText(m.editor_layout_no_dials());
	await expect(none).toBeVisible();
	await button.click();
	const dialog = page.getByRole('dialog', { name: m.dial_picker_title() });
	const colorsOf = (name: string) =>
		page.getByText(m.stack_label_with_layer({ setting: COLORS, layer: name }), { exact: true });
	const box = (name: string) => dialog.getByRole('checkbox', { name, exact: true });
	for (const name of [`${WIDTH} ${WAVES}`, `${COLORS} ${WAVES}`, `${COLORS} ${second}`])
		await box(name).click();
	await dialog.getByRole('button', { name: m.action_done() }).click();
	await expect(dialog).toBeHidden();
	await expect(button).toBeFocused();
	await expect(none).toBeHidden();

	// Two of one name say which layer they are of.
	await page.getByRole('button', { name: m.editor_layout_fewer() }).click();
	await expect(page.locator('[data-field="width"]').getByRole('spinbutton')).toBeVisible();
	await expect(colorsOf(second)).toBeVisible();
	await button.click();
	await expect(box(`${WIDTH} ${WAVES}`)).toBeChecked();
	await box(`${COLORS} ${second}`).click();
	await dialog.getByRole('button', { name: m.action_done() }).click();
	await expect(colorsOf(second)).toBeHidden();
	await expect(undo(page)).toHaveAccessibleName(
		m.editor_layout_undo_what({ what: m.editor_layout_change_dials() })
	);
	await page.getByRole('button', { name: m.draft_bar_show({ light: 'Shelf strip' }) }).click();
	await expect(page.getByText(m.draft_bar_on({ light: 'Shelf strip' }))).toBeVisible();

	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await page.getByRole('dialog').getByRole('button', { name: m.action_save() }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
	const { definition } = await read(
		request,
		`/api/v2/effects/${(await light(request, SHELF)).effect!.type}`
	);
	const dial = definition.dials.find(({ param }: { param: string }) => param === 'width');
	const width = page.locator(`[data-field="${dial.id}"]`).getByRole('spinbutton');
	await width.fill('70');
	await width.press('Tab');
	const config = async () => (await light(request, SHELF)).effect?.config ?? {};
	await expect.poll(async () => Object.values(await config())).toContain(0.7);
	expect(await config()).toHaveProperty('gradient'); // where the colors of an album go
	await expect(colorsOf(WAVES)).toBeVisible();
});

test('a light offers no more settings than LedFx takes', async ({ page }) => {
	await page.goto(`/#/effect-editor/${SHELF}`);
	for (let i = 0; i < 4; i++) {
		await page.getByRole('button', { name: m.layer_list_add() }).click();
		await page.getByRole('menuitem', { name: WAVES }).click();
	}
	await page.getByRole('button', { name: m.editor_layout_dials() }).click();
	const dialog = page.getByRole('dialog', { name: m.dial_picker_title() });
	const done = dialog.getByRole('button', { name: m.action_done() });
	const boxes = dialog.getByRole('checkbox');
	for (let i = 0; i < 25; i++) await boxes.nth(i).click();
	await expect(dialog.getByRole('alert')).toBeVisible();
	await expect(done).toBeDisabled();
	await boxes.first().click();
	await expect(dialog.getByRole('alert')).toBeHidden();
	await done.click();
	await expect(dialog).toBeHidden();
	await expect(page.getByRole('button', { name: m.action_save(), exact: true })).toBeEnabled();
});

test('a setting follows the sound, or a formula that LedFx checks', async ({ page, request }) => {
	await open(page);
	await page
		.getByRole('button', {
			name: m.follow_control_button_label({ label: speedDial.label })
		})
		.click();
	const speed = page.getByRole('group', {
		name: m.follow_control_group({ label: speedDial.label })
	});
	await speed.getByText(ledfxTexts.schemas_sound_kick_name, { exact: true }).click();
	await speed.getByText(m.follow_control_slow(), { exact: true }).click();
	await speed.getByRole('button', { name: m.action_done() }).click();
	await expect(speed).toContainText(ledfxTexts.schemas_sound_kick_name);

	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	await page
		.getByRole('button', {
			name: m.follow_control_button_label({ label: ledfxTexts.schemas_node_waves_width_title })
		})
		.click();
	await page.getByRole('button', { name: m.follow_control_formula() }).click();
	const formula = page.getByRole('textbox', {
		name: m.formula_field_label({ label: ledfxTexts.schemas_node_waves_width_title })
	});
	await formula.fill('0.2 + bas');
	await expect(page.getByRole('alert')).toContainText('7');
	await expect(page.getByText(m.draft_bar_stale({ light: 'Shelf strip' }))).toBeVisible();
	await expect(page.getByRole('button', { name: m.action_save(), exact: true })).toBeDisabled();
	await formula.fill('0.2 + bass');
	await expect(page.getByRole('alert')).toBeHidden();

	await page.getByRole('button', { name: m.editor_layout_save_as() }).click();
	const name = page.getByRole('textbox', { name: m.shared_name() });
	await expect(name).toHaveValue(m.shared_numbered_name({ name: 'Mine', number: 2 }));
	await name.fill('Kicking');
	await page.getByRole('dialog').getByRole('button', { name: m.action_save() }).click();
	await expect(page.getByRole('heading', { name: 'Kicking' })).toBeVisible();
	const now = (await light(request, SHELF)).effect!.type;
	expect((await saved(request, now)).waves).toMatchObject({
		speed: { follow: 'kick', rise_ms: 500 },
		width: { formula: '0.2 + bass' }
	});
	expect((await saved(request)).waves).toMatchObject({ width: 0.4 });
});

test('a test beat moves what follows the sound while no music plays, for this draft alone', async ({
	page,
	request
}) => {
	await open(page);
	const beat = page.getByRole('button', { name: m.draft_bar_test_beat() });
	await beat.click();
	await expect(beat).toHaveAttribute('aria-pressed', 'true');
	await expect.poll(() => drafts(request)).toMatchObject([{ sound: 'test' }]);

	// Each signal shows what LedFx makes up for it.
	await page
		.getByRole('button', {
			name: m.follow_control_button_label({ label: speedDial.label })
		})
		.click();
	const bass = page.locator('[data-meter="bass"]');
	const levels = new Set<string>();
	await expect
		.poll(async () => levels.add(await bass.evaluate((meter) => meter.style.scale)).size)
		.toBeGreaterThan(3);

	await beat.click();
	await expect.poll(() => drafts(request)).toMatchObject([{ sound: 'live' }]);
});

test('the light is somebody else’s too: it is taken, given back, and left', async ({
	page,
	request
}) => {
	const isTrying = page.getByText(m.draft_bar_on({ light: 'Shelf strip' }));
	await open(page);
	await run(request, SHELF, 'rainbow');
	await expect(page.getByText(m.draft_bar_lost_effect({ light: 'Shelf strip' }))).toBeVisible();
	await page.getByRole('button', { name: m.draft_bar_return({ light: 'Shelf strip' }) }).click();
	await expect(isTrying).toBeVisible();
	await page
		.getByRole('button', { name: m.draft_bar_put_back({ name: typeName('effect', 'rainbow') }) })
		.click();
	await expect(page.getByText(m.draft_bar_given_back({ light: 'Shelf strip' }))).toBeVisible();
	// The page goes on showing what is made, now by itself.
	await expect(page.getByText(m.draft_bar_on_screen())).toBeVisible();
	const own = page.getByLabel(m.effect_editor_preview());
	await expect(own).toBeVisible();
	await expect.poll(() => colorsIn(own)).toBeGreaterThan(5);
	await page.getByRole('button', { name: m.draft_bar_test_beat() }).click();
	await expect.poll(() => drafts(request)).toMatchObject([{ sound: 'test', virtual_id: null }]);

	// A light that is off is switched on for it.
	await page.getByRole('button', { name: m.draft_bar_return({ light: 'Shelf strip' }) }).click();
	await expect(isTrying).toBeVisible();
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: false } });
	await page.getByRole('button', { name: m.draft_bar_turn_on({ light: 'Shelf strip' }) }).click();
	await expect(isTrying).toBeVisible();

	// LedFx ends one that nobody renews.
	const [draft] = await drafts(request);
	await request.delete(`/api/v2/effect-drafts/${draft.id}`);
	await expect(page.getByText(m.draft_bar_lost_ended({ light: 'Shelf strip' }))).toBeVisible();
	const again = page.getByRole('button', { name: m.draft_bar_return({ light: 'Shelf strip' }) });
	await again.focus();
	await page.keyboard.press('Enter');
	await expect(
		page.getByRole('button', {
			name: m.draft_bar_put_back({ name: typeName('effect', 'rainbow') })
		})
	).toBeFocused();
	await expect(isTrying).toBeVisible();

	await page.getByRole('button', { name: m.draft_bar_other() }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('combobox', { name: m.choose_light_label() }).click();
	await page.getByRole('option', { name: 'Desk' }).click();
	await dialog.getByRole('button', { name: m.effect_editor_light_action() }).click();
	await expect(page.getByText(m.draft_bar_on({ light: 'Desk' }))).toBeVisible();
	await expect(page.getByLabel(m.light_preview_label({ name: 'Desk' }))).toBeVisible();
	await page.getByRole('link', { name: 'Desk' }).click();
	await expect(page.getByRole('heading', { name: 'Desk', level: 1 })).toBeVisible();
	await expect.poll(() => drafts(request)).toEqual([]);
});

test('settings that a light has can be kept in the effect, for every light that runs it', async ({
	page,
	request
}) => {
	await run(request, DESK, mine);
	await page.goto(`/#/lights/${SHELF}`);
	const keep = page.getByRole('button', { name: m.own_effect_keep() });
	const speed = page.locator(`[data-field="${speedDial.id}"]`).getByRole('spinbutton');
	await expect(speed).toBeVisible();
	await expect(keep).toBeHidden();
	await speed.fill('2');
	await speed.press('Tab');
	await keep.click();
	const dialog = page.getByRole('dialog', { name: m.own_effect_keep_title({ name: 'Mine' }) });
	await expect(dialog.getByRole('listitem')).toHaveText(['Desk']);
	// What somebody else sets meanwhile isn’t what was asked about.
	const config = { waves_speed: 3 };
	const url = `/api/v2/virtuals/${SHELF}/effect`;
	expect(await request.patch(url, { data: { config } })).toBeOK();
	await expect(speed).toHaveValue('3');
	await dialog.getByRole('button', { name: m.own_effect_keep_action() }).click();
	await expect(dialog).toBeHidden();
	await expect(keep).toBeVisible();
	expect((await saved(request)).waves).toMatchObject({ speed: 2 });
	await expect
		.poll(async () => JSON.stringify((await light(request, DESK)).effect))
		.toContain('"waves_speed":2');
});

test('nobody loses work because the effect is removed meanwhile', async ({ page, request }) => {
	await open(page);
	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	await expect(page.getByRole('button', { name: layer, exact: true })).toBeFocused();
	await page.getByRole('button', { name: m.layer_list_hide({ name: layer }) }).click();
	await expect(page.getByText(m.draft_bar_dark({ light: 'Shelf strip' }))).toBeVisible();
	await run(request, SHELF, 'rainbow');
	expect(await request.delete(`/api/v2/effects/${mine}`)).toBeOK();
	await expect(page.getByText(m.draft_bar_lost_effect({ light: 'Shelf strip' }))).toBeVisible();
	await expect(page.getByText(m.effect_editor_removed({ name: 'Mine' }))).toBeVisible();
	await expect(page.getByRole('button', { name: m.action_save(), exact: true })).toBeDisabled();
	// Also when LedFx has let go of it, as after it started again.
	const [draft] = await drafts(request);
	await request.delete(`/api/v2/effect-drafts/${draft.id}`);
	await expect(page.getByText(m.draft_bar_lost_ended({ light: 'Shelf strip' }))).toBeVisible();
	await page.getByRole('button', { name: m.editor_layout_save_as() }).click();
	await page.getByRole('textbox', { name: m.shared_name() }).fill('Rescued');
	await page.getByRole('dialog').getByRole('button', { name: m.action_save() }).click();
	// It was on no light, so it leads to where the effects are.
	await expect(page.getByRole('heading', { name: 'Rescued', exact: true })).toBeVisible();
});

test('from an address, it opens without touching the light', async ({ page, request }) => {
	await page.goto(`/#/lights/${SHELF}`);
	await page.getByRole('link', { name: m.own_effect_layers() }).click();
	await expect(page.getByText(m.draft_bar_on({ light: 'Shelf strip' }))).toBeVisible();
	// The page says so before LedFx has answered. One that goes before that can't end the draft, and
	// LedFx does it after 5 s. Once it is renewed, the page knows it.
	await expect.poll(async () => (await drafts(request))[0]?.duration_s).toBe(150);
	await page.reload();
	await expect(page.getByText(m.draft_bar_not_shown({ light: 'Shelf strip' }))).toBeVisible();
	await expect.poll(() => drafts(request)).toEqual([]);

	// What is changed is checked by LedFx, and still on no light.
	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	await page.getByRole('button', { name: m.layer_list_hide({ name: layer }) }).click();
	await expect.poll(async () => (await drafts(request))[0]?.virtual_id).toBe(null);
	await expect(page.getByText(m.draft_bar_not_shown({ light: 'Shelf strip' }))).toBeVisible();
	await expect(page.getByText(m.draft_bar_dark_screen())).toBeVisible();
	await page.getByRole('button', { name: m.layer_list_show({ name: layer }) }).click();
	await expect.poll(() => colorsIn(page.getByLabel(m.effect_editor_preview()))).toBeGreaterThan(5);
	await page.getByRole('button', { name: m.layer_list_hide({ name: layer }) }).click();
	await page.getByRole('button', { name: m.draft_bar_show({ light: 'Shelf strip' }) }).click();
	await expect(page.getByText(m.draft_bar_dark({ light: 'Shelf strip' }))).toBeVisible();
});

test('a save that LedFx had no time for can be tried again', async ({ page, request }) => {
	await run(request, SHELF, 'rainbow'); // else it asks first, as a light runs it
	await open(page);
	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	const drafts = '**/api/v2/effect-drafts/**';
	await page.route(drafts, (route) =>
		route.fulfill({ status: 503, json: { title: 'Busy', status: 503, detail: 'LedFx is busy.' } })
	);
	const width = page.locator('[data-field="width"]').getByRole('spinbutton');
	await width.fill('20');
	await width.press('Tab');
	await expect(page.getByText('LedFx is busy.')).toBeVisible();
	const save = page.getByRole('button', { name: m.action_save(), exact: true });
	await save.click();
	await expect(page.getByText(m.effect_editor_not_saved())).toBeVisible();
	await expect(save).toBeEnabled();

	await page.unroute(drafts);
	await save.click();
	await expect(page.getByRole('heading', { name: 'Shelf strip', level: 1 })).toBeVisible();
	expect((await saved(request)).waves!.width).toBe(0.2);
});

test('work that was not saved is there again after the browser threw the page away', async ({
	page,
	context,
	request
}) => {
	const address = `/#/effect-editor/${SHELF}/${mine}`;
	const widthOn = async (page: Page) => {
		await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
		return page.locator('[data-field="width"]').getByRole('spinbutton');
	};
	const back = (page: Page) => page.getByText(m.effect_editor_unsaved_back({ name: 'Mine' }));
	await open(page);
	const first = await widthOn(page);
	await first.fill('20');
	await first.press('Tab');
	await expect(page.getByText(m.editor_layout_not_saved(), { exact: true })).toBeVisible();
	await page.close();
	await saveElsewhere(request, 0.6);

	const second = await context.newPage();
	await second.goto(address);
	await expect(back(second)).toBeVisible();
	const width = await widthOn(second);
	await expect(width).toHaveValue('20');
	// The light waits until somebody asks, and the other version isn't lost without a word.
	await expect(second.getByText(m.draft_bar_not_shown({ light: 'Shelf strip' }))).toBeVisible();
	await expect(second.getByText(m.effect_editor_newer({ name: 'Mine' }))).toBeVisible();
	await undo(second).click();
	await expect(width).toHaveValue('60');
	await expect(second.getByText(m.shared_saved(), { exact: true })).toBeVisible();

	// Whoever leaves without saving means it.
	await width.fill('30');
	await width.press('Tab');
	await second.getByRole('link', { name: m.page_scenes() }).first().click();
	await second.getByRole('button', { name: m.leave_dialog_leave() }).click();
	await expect(second.getByRole('heading', { name: m.page_scenes(), level: 1 })).toBeVisible();
	await second.goto(address);
	await expect(await widthOn(second)).toHaveValue('60');
	await expect(back(second)).toBeHidden();
});

test('a link while it is saved waits for LedFx, and nothing is lost', async ({ page, request }) => {
	await run(request, SHELF, 'rainbow'); // else it asks first, as a light runs it
	await open(page);
	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	const width = page.locator('[data-field="width"]').getByRole('spinbutton');
	await width.fill('20');
	await width.press('Tab');
	let answer = () => {};
	let isAsked = false;
	await page.route('**/api/v2/effect-drafts/*/save', async (route) => {
		isAsked = true;
		await new Promise<void>((resolve) => (answer = resolve));
		await route.continue();
	});
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await expect.poll(() => isAsked).toBe(true);
	await page.getByRole('link', { name: m.page_scenes() }).first().click();
	await expect(page).toHaveURL(/#\/effect-editor\//);
	await expect(page.getByRole('dialog')).toBeHidden();
	answer();
	await expect(page.getByRole('heading', { name: m.page_scenes(), level: 1 })).toBeVisible();
	expect((await saved(request)).waves!.width).toBe(0.2);
});

test('what somebody else saved meanwhile is not lost without a word', async ({ page, request }) => {
	await open(page);
	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	const width = page.locator('[data-field="width"]').getByRole('spinbutton');
	await expect(width).toHaveValue('40');

	// Nothing was changed here, so the page goes on from the new one.
	await saveElsewhere(request, 0.6);
	await expect(page.getByText(m.effect_editor_newer_shown({ name: 'Mine' }))).toBeVisible();
	await expect(width).toHaveValue('60');
	await expect(page.getByText(m.shared_saved(), { exact: true })).toBeVisible();

	await width.fill('20');
	await width.press('Tab');
	await saveElsewhere(request, 0.8);
	const newer = page.getByText(m.effect_editor_newer({ name: 'Mine' }));
	await expect(newer).toBeVisible();
	await expect(width).toHaveValue('20');
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	const dialog = page.getByRole('dialog', { name: m.effect_editor_save_title({ name: 'Mine' }) });
	await expect(dialog).toContainText(m.effect_editor_save_replaces());
	await dialog.getByRole('button', { name: m.editor_layout_save_as() }).click();
	await expect(dialog).toBeHidden();
	await expect(page.getByRole('textbox', { name: m.shared_name() })).toHaveValue(
		m.shared_numbered_name({ name: 'Mine', number: 2 })
	);
	await page.getByRole('button', { name: m.action_cancel() }).click();
	expect((await saved(request)).waves).toMatchObject({ width: 0.8 });

	// The other version can be looked at, and undone.
	await page.getByRole('button', { name: m.effect_editor_show_newer() }).click();
	await expect(newer).toBeHidden();
	await expect(width).toHaveValue('80');
	await undo(page).click();
	await expect(width).toHaveValue('20');
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
	expect((await saved(request)).waves).toMatchObject({ width: 0.2 });
});

test('a version that is saved elsewhere while the page asks is not lost either', async ({
	page,
	request
}) => {
	await run(request, DESK, mine);
	await open(page);
	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	await page.getByRole('button', { name: m.layer_list_hide({ name: layer }) }).click();
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	const dialog = page.getByRole('dialog', { name: m.effect_editor_save_title({ name: 'Mine' }) });
	await expect(dialog).toContainText(m.effect_editor_save_about());
	await expect(dialog).not.toContainText(m.effect_editor_save_replaces());
	await saveElsewhere(request, 0.7);
	await expect(dialog).toContainText(m.effect_editor_save_replaces());
	await expect(dialog.getByRole('button', { name: m.editor_layout_save_as() })).toBeVisible();
});

test('opened in a new tab, neither tab touches the light', async ({ page, context, request }) => {
	await page.goto(`/#/lights/${SHELF}`);
	const opened = context.waitForEvent('page');
	const link = page.getByRole('link', { name: m.own_effect_layers() });
	await link.click({ modifiers: ['ControlOrMeta'] });
	const waits = m.draft_bar_not_shown({ light: 'Shelf strip' });
	await expect((await opened).getByText(waits)).toBeVisible();
	await page.goto(`/#/effect-editor/${SHELF}/${mine}`);
	await expect(page.getByText(waits)).toBeVisible();
	expect(await drafts(request)).toEqual([]);
});

test('a page that goes before LedFx answers leaves the light only for a moment', async ({
	page,
	request
}) => {
	const durations: number[] = [];
	page.on('request', (sent) => {
		if (sent.url().includes('/effect-drafts') && sent.postData()) {
			durations.push(sent.postDataJSON().duration_s);
		}
	});
	await open(page);
	await expect.poll(async () => (await drafts(request))[0].duration_s).toBe(150);
	expect(durations.slice(0, 2)).toEqual([5, 150]);
});

test('the editor begins with a setting that was changed just before', async ({ page }) => {
	await page.goto(`/#/lights/${SHELF}`);
	const speed = page.locator(`[data-field="${speedDial.id}"]`).getByRole('spinbutton');
	await expect(speed).toBeVisible();
	await page.route(`**/virtuals/${SHELF}/effect`, async (route) => {
		if (route.request().method() === 'PATCH') await new Promise((done) => setTimeout(done, 1000));
		await route.continue();
	});
	await speed.fill('2');
	await speed.press('Tab');
	await page.getByRole('link', { name: m.own_effect_layers() }).click();
	await expect(
		page.getByText(m.effect_editor_own_settings({ light: 'Shelf strip' }))
	).toBeVisible();
	await expect(page.locator('[data-field="speed"]').getByRole('spinbutton')).toHaveValue('2');
});

test('nothing changes while it is saved, and when that fails the work is there', async ({
	page
}) => {
	await open(page);
	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	await page.getByRole('button', { name: m.layer_list_hide({ name: layer }) }).click();
	let answer = () => {};
	const held = new Promise<void>((done) => (answer = done));
	await page.route('**/effect-drafts/*/save', async (route) => {
		await held;
		await route.fulfill({ status: 500, json: {} });
	});
	const asked = page.waitForRequest('**/effect-drafts/*/save');
	const save = page.getByRole('button', { name: m.action_save(), exact: true });
	await save.focus();
	await page.keyboard.press('Enter');
	await asked;
	await page.keyboard.press('ControlOrMeta+z');
	answer();
	await expect(page.getByText(m.effect_editor_not_saved())).toBeVisible();
	await expect(save).toBeFocused();
	await expect(
		page.getByRole('button', {
			name: m.layer_list_show({ name: layer })
		})
	).toBeVisible();
});

test('a layer and its mask show effects of LedFx', async ({ page, request }) => {
	const EFFECT = ledfxTexts.schemas_node_effect_name;
	const SMOKE = typeName('effect', 'smoke2d');
	const PLASMA = typeName('effect', 'plasma2d');
	const nodes = async () => {
		const { definition } = (await drafts(request))[0];
		type Node = { type: string; inputs?: Record<string, string>; params?: Record<string, unknown> };
		return definition.nodes as Node[];
	};
	const shown = async () =>
		(await nodes()).filter(({ type }) => type === 'effect').map(({ params }) => params?.effect);
	await open(page);
	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	await page.getByRole('button', { name: m.layer_list_add() }).click();
	await page.getByRole('menuitem', { name: new RegExp(`^${EFFECT}`) }).click();
	const settings = (name: string) =>
		page.getByRole('region', { name: m.editor_layout_settings({ name }), exact: true });
	expect(await faults(page)).toEqual([]);

	// What can't be a layer isn't offered.
	await expect(settings(EFFECT).getByRole('button', { name: SMOKE, exact: true })).toBeVisible();
	const blender = typeName('effect', 'blender');
	await expect(settings(EFFECT).getByRole('button', { name: blender, exact: true })).toHaveCount(0);

	// The layer is called like its effect, and doesn't hide the ones below.
	await settings(EFFECT).getByRole('button', { name: SMOKE, exact: true }).click();
	const change = (name: string) =>
		settings(SMOKE).getByRole('button', { name: `${name} ${m.action_change()}`, exact: true });
	await expect(change(SMOKE)).toBeFocused();
	await expect.poll(shown).toEqual([{ type: 'smoke2d', config: {} }]);
	expect((await nodes()).at(-1)!.params).toEqual({ mode: 'lighten' });

	const brightness = settings(SMOKE).locator('[data-field="brightness"]').getByRole('spinbutton');
	await brightness.fill('40');
	await brightness.press('Enter');
	await expect.poll(shown).toEqual([{ type: 'smoke2d', config: { brightness: 0.4 } }]);
	const presets = settings(SMOKE).getByRole('group', { name: m.shared_presets() });
	const preset = presets.getByRole('button').nth(1);
	await preset.click();
	await expect(preset).toHaveAttribute('aria-pressed', 'true');
	await undo(page).click();
	await expect(brightness).toHaveValue('40');

	// Another effect, or none after all.
	await change(SMOKE).click();
	await settings(SMOKE)
		.getByRole('button', { name: m.light_page_back({ name: SMOKE }) })
		.click();
	await expect(change(SMOKE)).toBeFocused();

	const mixing = settings(SMOKE).getByRole('button', { name: m.layer_settings_mixing() });
	await expect(mixing).toHaveAttribute('aria-expanded', 'true');
	await settings(SMOKE).getByLabel(m.layer_settings_mask(), { exact: true }).click();
	await page.getByRole('option', { name: EFFECT, exact: true }).click();
	await settings(SMOKE).getByRole('button', { name: PLASMA, exact: true }).click();
	await expect(change(PLASMA)).toBeFocused();
	expect(await faults(page)).toEqual([]);

	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await expect(page.getByText(m.effect_editor_runs({ light: 'Shelf strip' }))).toBeVisible();
	const { definition } = await read(request, `/api/v2/effects/${mine}`);
	const saved = definition.nodes.filter(({ type }: { type: string }) => type === 'effect');
	expect(saved.map(({ params }: { params: object }) => params)).toEqual([
		{ effect: { type: 'smoke2d', config: { brightness: 0.4 } } },
		{ effect: { type: 'plasma2d', config: {} } }
	]);
});

/** Notes where each of these is in every frame from now on, and gives the places once asked. */
async function watchPlaces(page: Page, selectors: Record<string, string>) {
	await page.evaluate((selectors) => {
		const places: Record<string, string[]> = {};
		const look = () => {
			for (const [name, selector] of Object.entries(selectors)) {
				const box = document.querySelector(selector)?.getBoundingClientRect();
				const place = box && `${box.top} to ${box.bottom}`;
				if (place && places[name]?.at(-1) !== place) (places[name] ??= []).push(place);
			}
			requestAnimationFrame(look);
		};
		look();
		Object.assign(window, { places });
	}, selectors);
	return () =>
		page.evaluate(() => (window as unknown as { places: Record<string, string[]> }).places);
}

for (const width of [1280, 390]) {
	test(`a slider stays under the finger while LedFx slows the effect down, ${width} pixels wide`, async ({
		page
	}) => {
		await page.setViewportSize({ width, height: 844 });
		let now: { slowed: string | null; slowest?: string } = { slowed: null };
		await page.route('**/api/v2/effect-drafts/*', async (route) => {
			if (!['GET', 'PATCH'].includes(route.request().method())) return route.fallback();
			const response = await route.fetch();
			if (!response.ok()) return route.fulfill({ response }); // it has ended
			const draft = await response.json();
			const slowest = draft.definition.nodes.find(
				({ type }: { type: string }) => type === now.slowest
			);
			const json = { ...draft, slowed: now.slowed, slowest_node: slowest?.id ?? null };
			await route.fulfill({ response, json });
		});
		await open(page);
		await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
		await page.getByRole('button', { name: m.layer_list_add() }).click();
		await page.getByRole('menuitem', { name: new RegExp(`^${SPARKS}`) }).click();
		if (width < 768) await page.getByRole('button', { name: m.editor_layout_layers() }).click();
		await page.getByRole('button', { name: layer, exact: true }).click();

		const slider = page.locator('[data-field="width"]').getByRole('slider');
		await slider.evaluate((each) => each.scrollIntoView({ block: 'center' }));
		const places = await watchPlaces(page, {
			bar: '[data-on-top]',
			slider: '[data-field="width"] [role=slider]'
		});
		const box = (await slider.boundingBox())!;
		const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
		await page.mouse.move(x, y);
		await page.mouse.down();
		const note = page.locator('[data-on-top]').getByRole('status').nth(1);
		const states = [
			{ slowed: 'half_size', says: m.draft_bar_coarser() },
			{ slowed: 'half_rate', says: m.draft_bar_less_often() },
			{ slowed: 'half_rate', slowest: 'waves', says: m.draft_bar_less_often_for({ name: layer }) },
			{ slowed: null, says: '' }
		];
		for (const [index, { says, ...state }] of states.entries()) {
			now = state;
			await page.mouse.move(x + 15 * (index + 1), y);
			await expect(note).toHaveText(says);
		}
		await page.mouse.up();
		const seen = await places();
		expect(seen.bar).toHaveLength(1);
		expect(seen.slider).toHaveLength(1);
	});
}

test('the settings of a chosen effect come at once with its presets', async ({ page }) => {
	await page.route(/\/api\/v2\/.*presets/, async (route) => {
		await new Promise((done) => setTimeout(done, 400));
		await route.continue();
	});
	await open(page);
	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	await page.getByRole('button', { name: m.layer_list_add() }).click();
	await page
		.getByRole('menuitem', { name: new RegExp(`^${ledfxTexts.schemas_node_effect_name}`) })
		.click();
	const SMOKE = typeName('effect', 'smoke2d');
	const smoke = page.getByRole('button', { name: SMOKE, exact: true });
	await smoke.scrollIntoViewIfNeeded();
	const places = await watchPlaces(page, {
		settings: '[data-field="brightness"]',
		mixing: '[data-field="opacity"]'
	});
	await smoke.click();
	const presets = page.getByRole('group', { name: m.shared_presets() });
	await expect(presets).toBeVisible();
	await expect(page.locator('[data-effect]')).toBeFocused();
	const chosen = await places();
	expect(chosen.settings).toHaveLength(1);
	// Once below the list of effects, and once below the settings.
	expect(chosen.mixing).toHaveLength(2);

	// The same when a layer is opened whose presets this page hasn't read yet.
	await page.reload();
	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	const again = await watchPlaces(page, {
		settings: '[data-field="brightness"]',
		mixing: '[data-field="opacity"]'
	});
	await smoke.click();
	await expect(presets).toBeVisible();
	expect((await again()).settings).toHaveLength(1);
});

test('the list of effects that somebody opened again stays open', async ({ page }) => {
	let answer = () => {};
	const isAsked = new Promise<void>((done) => (answer = done));
	await page.route(/\/api\/v2\/.*plasma2d\/presets/, async (route) => {
		await isAsked;
		await route.continue();
	});
	await open(page);
	await page.getByRole('button', { name: m.editor_layout_show_layers() }).click();
	await page.getByRole('button', { name: m.layer_list_add() }).click();
	await page
		.getByRole('menuitem', { name: new RegExp(`^${ledfxTexts.schemas_node_effect_name}`) })
		.click();
	const [SMOKE, PLASMA] = [typeName('effect', 'smoke2d'), typeName('effect', 'plasma2d')];
	const change = (name: string) =>
		page.getByRole('button', { name: `${name} ${m.action_change()}`, exact: true });
	await page.getByRole('button', { name: SMOKE, exact: true }).click();
	await change(SMOKE).click();
	await page.getByRole('button', { name: PLASMA, exact: true }).click();
	await page.getByRole('button', { name: m.light_page_back({ name: SMOKE }) }).click();
	await change(PLASMA).click();
	const answered = page.waitForResponse(/plasma2d\/presets/);
	answer();
	await answered;
	const list = page.getByRole('heading', { name: m.part_row_choose() });
	await expect(list).toBeFocused();
	await page.waitForTimeout(200);
	await expect(list).toBeVisible();
});

test('a light sets what an effect in a layer shows', async ({ page, request }) => {
	await page.goto(`/#/effect-editor/${SHELF}`);
	await page.getByRole('button', { name: m.layer_list_add() }).click();
	await page
		.getByRole('menuitem', { name: new RegExp(`^${ledfxTexts.schemas_node_effect_name}`) })
		.click();
	const SMOKE = typeName('effect', 'smoke2d');
	await page.getByRole('button', { name: SMOKE, exact: true }).click();
	const settings = page.getByRole('region', { name: m.editor_layout_settings({ name: SMOKE }) });
	const brightness = settings.locator('[data-field="brightness"]').getByRole('spinbutton');
	await brightness.fill('40');
	await brightness.press('Tab');

	const BRIGHTNESS = ledfxTexts.schemas_brightness_title;
	const dialog = page.getByRole('dialog', { name: m.dial_picker_title() });
	await page.getByRole('button', { name: m.editor_layout_dials() }).click();
	await dialog.getByRole('checkbox', { name: `${BRIGHTNESS} ${SMOKE}`, exact: true }).click();
	expect(await faults(page)).toEqual([]);
	await dialog.getByRole('button', { name: m.action_done() }).click();

	// Here it is the same setting, in one step for Undo.
	await page.getByRole('button', { name: m.editor_layout_fewer() }).click();
	await expect(brightness).toBeHidden();
	const alone = page.locator('[data-field="brightness"]').getByRole('spinbutton');
	await expect(alone).toHaveValue('40');
	await alone.fill('50');
	await alone.press('Tab');
	const what = m.stack_label_with_layer({ setting: BRIGHTNESS, layer: SMOKE });
	await expect(undo(page)).toHaveAccessibleName(m.editor_layout_undo_what({ what }));

	await page.getByRole('button', { name: m.draft_bar_show({ light: 'Shelf strip' }) }).click();
	await expect(page.getByText(m.draft_bar_on({ light: 'Shelf strip' }))).toBeVisible();
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await page.getByRole('dialog').getByRole('button', { name: m.action_save() }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));

	const made = (await light(request, SHELF)).effect!.type;
	const { definition } = await read(request, `/api/v2/effects/${made}`);
	const [dial] = definition.dials;
	expect(dial).toMatchObject({ param: 'effect', setting: 'brightness' });
	expect((await saved(request, made)).effect).toMatchObject({
		effect: { type: 'smoke2d', config: { brightness: 0.5 } }
	});
	// The effect has a brightness of its own there, so this one says whose it is.
	const onLight = page.locator(`[data-field="${dial.id}"]`);
	const label = m.stack_label_with_layer({ setting: BRIGHTNESS, layer: SMOKE });
	await expect(onLight.getByText(label, { exact: true })).toBeVisible();
	const number = onLight.getByRole('spinbutton');
	await expect(number).toHaveValue('50');
	await number.fill('30');
	await number.press('Tab');
	const config = async (): Promise<Record<string, unknown>> =>
		(await light(request, SHELF)).effect?.config ?? {};
	await expect.poll(async () => (await config())[dial.id]).toBe(0.3);
	expect((await config()).brightness).toBe(1);
});
