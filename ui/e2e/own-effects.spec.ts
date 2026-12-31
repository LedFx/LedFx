import { expect, lights, read, SHELF, test, choose } from './fixtures/ledfx';
import type { APIRequestContext, Page } from '@playwright/test';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts } from './fixtures/names';

type Effect = { id: string; name: string; builtin: boolean };
const saved = async (request: APIRequestContext) =>
	((await read(request, '/api/v2/effects')) as Effect[]).filter(({ builtin }) => !builtin);
const shelf = async (request: APIRequestContext) =>
	(await lights(request)).find(({ id }) => id === SHELF)!;
const recipe = (page: Page, name: string) =>
	page.getByRole('button', { name: new RegExp(`^${name}`) });
type Recipe = { id: string; name: string };
/** What LedFx calls a ready-made effect. */
const recipeName = async (request: APIRequestContext, id: string) =>
	((await read(request, '/api/v2/effect-recipes')) as Recipe[]).find((each) => each.id === id)!
		.name;

test.afterEach(async ({ request }) => {
	// A light that runs one keeps it from being removed.
	await request.put(`/api/v2/virtuals/${SHELF}/effect`, { data: { type: 'rainbow' } });
	for (const scene of await read(request, '/api/v2/scenes')) {
		await request.delete(`/api/v2/scenes/${scene.id}`);
	}
	for (const { id } of await saved(request)) {
		expect(await request.delete(`/api/v2/effects/${id}`)).toBeOK();
	}
});

test('a ready-made effect becomes your own, and is an effect like any other', async ({
	page,
	context,
	request
}) => {
	const bassWave = await recipeName(request, 'bass-wave');
	const kickRing = await recipeName(request, 'kick-ring');
	const again = m.shared_numbered_name({ name: bassWave, number: 2 });
	// Open all along: the new effect has to turn up without a reload.
	const elsewhere = await context.newPage();
	await elsewhere.goto(`/#/lights/${SHELF}`);
	const theirs = elsewhere.getByRole('region', { name: ledfxTexts.schemas_category_my_effects });
	await expect(elsewhere.getByRole('link', { name: m.light_page_own_effect() })).toBeVisible();
	await expect(theirs).toHaveCount(0);

	await page.goto(`/#/lights/${SHELF}`);
	await page.getByRole('link', { name: m.light_page_own_effect() }).click();
	await expect(recipe(page, kickRing)).toContainText(m.recipe_gallery_suits_matrix());
	await expect(recipe(page, bassWave)).not.toContainText(m.recipe_gallery_suits_matrix());
	await recipe(page, bassWave).click();
	const dialog = page.getByRole('dialog', { name: m.own_effects_saved({ name: bassWave }) });
	await expect(dialog).toBeVisible();
	await expect(theirs.getByRole('button', { name: bassWave })).toBeVisible();

	// The light whose page led here is the one that is offered.
	await expect(dialog.getByRole('combobox', { name: m.choose_light_label() })).toContainText(
		'Shelf'
	);
	await dialog.getByRole('button', { name: m.own_effects_run_action() }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
	const [mine] = await saved(request);
	await expect.poll(async () => (await shelf(request)).effect?.type).toBe(mine!.id);
	await expect(elsewhere.getByRole('button', { name: bassWave, exact: true })).toHaveAttribute(
		'aria-pressed',
		'true'
	);

	// Its dials are its settings, and take presets and scenes.
	const { definition } = await read(request, `/api/v2/effects/${mine!.id}`);
	const dial = definition.dials.find(({ param }: { param: string }) => param === 'speed').id;
	const speed = page.locator(`[data-field="${dial}"]`).getByRole('spinbutton');
	await speed.fill('2');
	await speed.press('Enter');
	const presets = page.getByRole('region', { name: m.shared_presets() });
	await presets.getByRole('button', { name: m.preset_picker_save_as() }).click();
	await page.getByRole('textbox', { name: m.shared_name() }).fill('Fast');
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await expect(presets.getByRole('button', { name: 'Fast', exact: true })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	await page.goto('/#/scenes');
	await page.getByRole('button', { name: m.shared_save_scene() }).click();
	await page.getByRole('textbox', { name: m.shared_name() }).fill('Waves');
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Waves' })).toBeVisible();

	// A second copy gets a name that is free. No light is chosen when none was named.
	await page.goto('/#/own-effects');
	await recipe(page, bassWave).click();
	const second = page.getByRole('dialog', { name: m.own_effects_saved({ name: again }) });
	await expect(second.getByRole('combobox', { name: m.choose_light_label() })).toContainText(
		m.choose_light_choose()
	);
	await expect(second.getByRole('button', { name: m.own_effects_run_action() })).toBeDisabled();
	await second.getByRole('button', { name: m.own_effects_not_now() }).click();
	await expect(page.getByRole('heading', { name: again, exact: true })).toBeVisible();
});

test('rename, duplicate and remove one of your own', async ({ page, request }) => {
	const kickSparks = await recipeName(request, 'kick-sparks');
	const copy = m.shared_numbered_name({ name: 'Party', number: 2 });
	await page.goto('/#/own-effects');
	await recipe(page, kickSparks).click();
	await page.getByRole('button', { name: m.own_effects_not_now() }).click();

	await choose(page, kickSparks, m.action_rename_more());
	await page.getByRole('textbox', { name: m.shared_name() }).fill('Party');
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Party', exact: true })).toBeVisible();

	await choose(page, 'Party', m.action_duplicate_more());
	await expect(page.getByRole('textbox', { name: m.shared_name() })).toHaveValue(copy);
	await page.getByRole('button', { name: m.action_save(), exact: true }).click();
	await expect(page.getByRole('heading', { name: copy })).toBeVisible();
	await expect(page.getByText(m.own_effects_saved({ name: copy }))).toBeVisible();

	await page
		.getByRole('button', { name: m.own_effects_run_name({ name: 'Party' }), exact: true })
		.click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('combobox', { name: m.choose_light_label() }).click();
	await page.getByRole('option', { name: /^Shelf/ }).click();
	await dialog.getByRole('button', { name: m.own_effects_run_action() }).click();
	await expect(page.getByRole('heading', { level: 1, name: /^Shelf/ })).toBeVisible();

	// While a light uses it, it stays, and the page says which.
	await page.goto('/#/own-effects');
	await choose(page, 'Party', m.action_remove_more());
	await expect(dialog).toContainText(m.own_effects_remove_in_use());
	await expect(dialog.getByRole('link', { name: /^Shelf/ })).toBeVisible();
	await expect(dialog.getByRole('button', { name: m.action_remove() })).toBeDisabled();
	await dialog.getByRole('button', { name: m.action_cancel() }).click();

	await choose(page, copy, m.action_remove_more());
	await dialog.getByRole('button', { name: m.action_remove() }).click();
	await expect(page.getByRole('heading', { name: copy })).toHaveCount(0);
	expect((await saved(request)).map(({ name }) => name)).toEqual(['Party']);

	await page.goto('/#/explore');
	const explored = page.getByRole('listitem').filter({ hasText: m.own_effects_title() });
	await expect(explored).toContainText(m.explore_page_used());
});

test('each ready-made effect shows what it does, unless previews are paused', async ({
	page,
	request
}) => {
	await page.goto('/#/own-effects');
	const recipes: Recipe[] = await read(request, '/api/v2/effect-recipes');
	for (const { name } of recipes) {
		// One is missing? npm run effects:pictures
		const film = recipe(page, name).locator('.film');
		await expect(film, name).toHaveCSS('animation-play-state', 'running');
		const url = await film.evaluate((each) => getComputedStyle(each).backgroundImage.slice(5, -2));
		expect(await request.get(url), name).toBeOK();
	}
	await page.getByRole('button', { name: m.app_shell_pause_previews() }).click();
	await expect(page.locator('.film').first()).toHaveCSS('animation-play-state', 'paused');
});
