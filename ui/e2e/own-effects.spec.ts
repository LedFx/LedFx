import { expect, lights, read, SHELF, test } from './fixtures/ledfx';
import type { APIRequestContext, Page } from '@playwright/test';

type Effect = { id: string; name: string; builtin: boolean };
const saved = async (request: APIRequestContext) =>
	((await read(request, '/api/v2/effects')) as Effect[]).filter(({ builtin }) => !builtin);
const shelf = async (request: APIRequestContext) =>
	(await lights(request)).find(({ id }) => id === SHELF)!;
const recipe = (page: Page, name: string) =>
	page.getByRole('button', { name: new RegExp(`^${name}`) });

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
	// Open all along: the new effect has to turn up without a reload.
	const elsewhere = await context.newPage();
	await elsewhere.goto(`/#/lights/${SHELF}`);
	const theirs = elsewhere.getByRole('region', { name: 'My effects' });
	await expect(elsewhere.getByRole('link', { name: 'Make your own' })).toBeVisible();
	await expect(theirs).toHaveCount(0);

	await page.goto(`/#/lights/${SHELF}`);
	await page.getByRole('link', { name: 'Make your own' }).click();
	await expect(recipe(page, 'Kick ring')).toContainText('Looks best on a matrix');
	await expect(recipe(page, 'Bass wave')).not.toContainText('Looks');
	await recipe(page, 'Bass wave').click();
	const dialog = page.getByRole('dialog', { name: '“Bass wave” is saved' });
	await expect(dialog).toBeVisible();
	await expect(theirs.getByRole('button', { name: 'Bass wave' })).toBeVisible();

	// The light whose page led here is the one that is offered.
	await expect(dialog.getByRole('combobox', { name: 'Light' })).toContainText('Shelf');
	await dialog.getByRole('button', { name: 'Run it' }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
	const [mine] = await saved(request);
	await expect.poll(async () => (await shelf(request)).effect?.type).toBe(mine!.id);
	await expect(elsewhere.getByRole('button', { name: 'Bass wave', exact: true })).toHaveAttribute(
		'aria-pressed',
		'true'
	);

	// Its dials are its settings, and take presets and scenes.
	const speed = page.getByRole('spinbutton', { name: 'Speed' });
	await speed.fill('2');
	await speed.press('Enter');
	const presets = page.getByRole('region', { name: 'Presets' });
	await presets.getByRole('button', { name: 'Save as preset' }).click();
	await page.getByRole('textbox', { name: 'Name' }).fill('Fast');
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	await expect(presets.getByRole('button', { name: 'Fast', exact: true })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	await page.goto('/#/scenes');
	await page.getByRole('button', { name: 'Save as scene' }).click();
	await page.getByRole('textbox', { name: 'Name' }).fill('Waves');
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Waves' })).toBeVisible();

	// A second copy gets a name that is free. No light is chosen when none was named.
	await page.goto('/#/own-effects');
	await recipe(page, 'Bass wave').click();
	const second = page.getByRole('dialog', { name: '“Bass wave 2” is saved' });
	await expect(second.getByRole('combobox', { name: 'Light' })).toContainText('Choose a light');
	await expect(second.getByRole('button', { name: 'Run it' })).toBeDisabled();
	await second.getByRole('button', { name: 'Not now' }).click();
	await expect(page.getByRole('heading', { name: 'Bass wave 2', exact: true })).toBeVisible();
});

test('rename, duplicate and remove one of your own', async ({ page, request }) => {
	await page.goto('/#/own-effects');
	await recipe(page, 'Kick sparks').click();
	await page.getByRole('button', { name: 'Not now' }).click();

	await page.getByRole('button', { name: 'Rename Kick sparks' }).click();
	await page.getByRole('textbox', { name: 'Name' }).fill('Party');
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Party', exact: true })).toBeVisible();

	await page.getByRole('button', { name: 'Duplicate Party' }).click();
	await expect(page.getByRole('textbox', { name: 'Name' })).toHaveValue('Party 2');
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Party 2' })).toBeVisible();

	await page.getByRole('button', { name: 'Run on a light: Party', exact: true }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('combobox', { name: 'Light' }).click();
	await page.getByRole('option', { name: /^Shelf/ }).click();
	await dialog.getByRole('button', { name: 'Run it' }).click();
	await expect(page.getByRole('heading', { level: 1, name: /^Shelf/ })).toBeVisible();

	// While a light uses it, it stays, and the page says which.
	await page.goto('/#/own-effects');
	await page.getByRole('button', { name: 'Remove Party', exact: true }).click();
	await expect(dialog).toContainText('Its presets are removed with it.');
	await expect(dialog).toContainText('It can’t be removed while these use it.');
	await expect(dialog.getByRole('link', { name: /^Shelf/ })).toBeVisible();
	await expect(dialog.getByRole('button', { name: 'Remove' })).toBeDisabled();
	await dialog.getByRole('button', { name: 'Cancel' }).click();

	await page.getByRole('button', { name: 'Remove Party 2' }).click();
	await dialog.getByRole('button', { name: 'Remove' }).click();
	await expect(page.getByRole('heading', { name: 'Party 2' })).toHaveCount(0);
	expect((await saved(request)).map(({ name }) => name)).toEqual(['Party']);

	await page.goto('/#/explore');
	const explored = page.getByRole('listitem').filter({ hasText: 'Make your own' });
	await expect(explored).toContainText('You use this');
});

test('each ready-made effect shows what it does, unless previews are paused', async ({
	page,
	request
}) => {
	await page.goto('/#/own-effects');
	const recipes: { name: string }[] = await read(request, '/api/v2/effect-recipes');
	for (const { name } of recipes) {
		// One is missing? npm run effects:pictures
		const film = recipe(page, name).locator('.film');
		await expect(film, name).toHaveCSS('animation-play-state', 'running');
		const url = await film.evaluate((each) => getComputedStyle(each).backgroundImage.slice(5, -2));
		expect(await request.get(url), name).toBeOK();
	}
	await page.getByRole('button', { name: 'Pause previews' }).click();
	await expect(page.locator('.film').first()).toHaveCSS('animation-play-state', 'paused');
});
