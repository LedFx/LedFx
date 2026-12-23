import type { APIRequestContext, Page } from '@playwright/test';
import { DESK, expect, lights, read, SHELF, test } from './fixtures/ledfx';

const drafts = (request: APIRequestContext) => read(request, '/api/v2/effect-drafts');
const light = async (request: APIRequestContext, id: string) =>
	(await lights(request)).find((each) => each.id === id)!;
const run = (request: APIRequestContext, id: string, type: string) =>
	request.put(`/api/v2/virtuals/${id}/effect`, { data: { type } });
const undo = (page: Page) => page.getByRole('button', { name: /^Undo/ });

let mine: string;
/** What is saved, by the type of its node. */
async function saved(request: APIRequestContext, id = mine) {
	const { definition } = await read(request, `/api/v2/effect-definitions/${id}`);
	const nodes: { type: string; params?: Record<string, unknown> }[] = definition.nodes;
	return Object.fromEntries(nodes.map(({ type, params }) => [type, params]));
}

test.beforeEach(async ({ request }) => {
	const recipes = await read(request, '/api/v2/effect-recipes');
	const { definition } = recipes.find(({ id }: { id: string }) => id === 'bass-wave');
	const data = { name: 'Mine', definition };
	const made = await (await request.post('/api/v2/effect-definitions', { data })).json();
	mine = made.id;
	await run(request, SHELF, mine);
});
test.afterEach(async ({ request }) => {
	for (const { id } of await drafts(request)) await request.delete(`/api/v2/effect-drafts/${id}`);
	await run(request, SHELF, 'rainbow');
	await request.delete(`/api/v2/virtuals/${DESK}/effect`);
	for (const { id } of await read(request, '/api/v2/effect-definitions')) {
		expect(await request.delete(`/api/v2/effect-definitions/${id}`)).toBeOK();
	}
});

test('change the layers of an effect while its light shows it, and save that', async ({
	page,
	context,
	request
}) => {
	await page.goto(`/#/lights/${SHELF}`);
	await page.getByRole('link', { name: 'Change its layers' }).click();
	await expect(page.getByRole('heading', { name: 'Mine', level: 1 })).toBeVisible();
	await expect(page.getByText('Shelf strip is trying this out')).toBeVisible();
	await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();

	// Somebody else sees it on the light, whose own effect stays what it is.
	const elsewhere = await context.newPage();
	await elsewhere.goto(`/#/lights/${SHELF}`);
	await expect(elsewhere.getByText('Somebody is trying something out')).toBeVisible();
	expect((await light(request, SHELF)).effect?.type).toBe(mine);

	await page.getByRole('button', { name: 'Show the layers' }).click();
	await page.getByRole('button', { name: 'Add a layer' }).click();
	await page.getByRole('menuitem', { name: /^Sparks/ }).click();
	const settings = page.getByRole('region', { name: 'Settings of Sparks' });
	const steady = settings.getByRole('spinbutton', { name: 'Steady sparks' });
	await steady.fill('0.5');
	await steady.press('Tab');
	const drawn = async () => JSON.stringify((await drafts(request))[0]?.definition);
	await expect.poll(drawn).toContain('"rate":0.5');

	// Undo takes back one thing at a time, and says which.
	await expect(undo(page)).toHaveAccessibleName('Undo: Steady sparks of Sparks');
	await undo(page).click();
	await expect(undo(page)).toHaveAccessibleName('Undo: add Sparks');
	await page.getByRole('button', { name: /^Redo/ }).click();
	await expect(steady).toHaveValue('0.5');

	// Nothing is lost without asking, nor saved without being told to.
	expect(await saved(request)).not.toHaveProperty('sparks');
	await page.getByRole('link', { name: 'Shelf strip' }).click();
	await page.getByRole('dialog').getByRole('button', { name: 'Stay' }).click();
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
	expect((await saved(request)).sparks).toMatchObject({ rate: 0.5 });
	await expect(elsewhere.getByText('Somebody is trying something out')).toBeHidden();
	expect(await drafts(request)).toEqual([]);
});

test('a setting follows the sound, or a formula that LedFx checks', async ({ page, request }) => {
	await page.goto(`/#/effect-editor/${SHELF}/${mine}`);
	await page.getByRole('button', { name: 'Follow, for Speed' }).click();
	const speed = page.getByRole('group', { name: 'Following, for Speed' });
	await speed.getByText('Kick', { exact: true }).click();
	await speed.getByText('Slow', { exact: true }).click();
	await speed.getByRole('button', { name: 'Done' }).click();
	await expect(speed).toContainText('follows Kick');

	await page.getByRole('button', { name: 'Show the layers' }).click();
	await page.getByRole('button', { name: 'Follow, for Width' }).click();
	await page.getByRole('button', { name: 'Formula…' }).click();
	const formula = page.getByRole('textbox', { name: 'Width, formula' });
	await formula.fill('0.2 + bas');
	await expect(page.getByRole('alert')).toContainText('At character 7');
	await expect(page.getByText('Shelf strip shows it as it was before this change.')).toBeVisible();
	await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
	await formula.fill('0.2 + bass');
	await expect(page.getByRole('alert')).toBeHidden();

	await page.getByRole('button', { name: 'Save as new…' }).click();
	const name = page.getByRole('textbox', { name: 'Name' });
	await expect(name).toHaveValue('Mine 2');
	await name.fill('Kicking');
	await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click();
	await expect(page.getByRole('heading', { name: 'Kicking' })).toBeVisible();
	const now = (await light(request, SHELF)).effect!.type;
	expect((await saved(request, now)).waves).toMatchObject({
		speed: { follow: 'kick', rise_ms: 500 },
		width: { formula: '0.2 + bass' }
	});
	expect((await saved(request)).waves).toMatchObject({ width: 0.4 });
});

test('the light is somebody else’s too: it is taken, given back, and left', async ({
	page,
	request
}) => {
	await page.goto(`/#/effect-editor/${SHELF}/${mine}`);
	const isTrying = page.getByText('Shelf strip is trying this out');
	await expect(isTrying).toBeVisible();
	await run(request, SHELF, 'rainbow');
	await expect(page.getByText('Shelf strip does something else now.')).toBeVisible();
	await page.getByRole('button', { name: 'Put it on Shelf strip again' }).click();
	await expect(isTrying).toBeVisible();
	await page.getByRole('button', { name: 'Put back Rainbow' }).click();
	await expect(page.getByText('Shelf strip does its own effect again.')).toBeVisible();

	// A light that is off is switched on for it.
	await page.getByRole('button', { name: 'Put it on Shelf strip again' }).click();
	await expect(isTrying).toBeVisible();
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: false } });
	await page.getByRole('button', { name: 'Switch Shelf strip on' }).click();
	await expect(isTrying).toBeVisible();

	// LedFx ends one that nobody renews.
	const [draft] = await drafts(request);
	await request.delete(`/api/v2/effect-drafts/${draft.id}`);
	await expect(page.getByText('This page was away for a while')).toBeVisible();
	await page.getByRole('button', { name: 'Put it on Shelf strip again' }).click();
	await expect(isTrying).toBeVisible();

	await page.getByRole('button', { name: 'Other light' }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('combobox', { name: 'Light' }).click();
	await page.getByRole('option', { name: 'Desk' }).click();
	await dialog.getByRole('button', { name: 'Try it there' }).click();
	await expect(page.getByText('Desk is trying this out')).toBeVisible();
	await expect(page.getByLabel('Live preview of Desk')).toBeVisible();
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
	const keep = page.getByRole('button', { name: 'Keep these settings in it' });
	const speed = page.getByRole('spinbutton', { name: 'Speed' });
	await expect(speed).toBeVisible();
	await expect(keep).toBeHidden();
	await speed.fill('2');
	await speed.press('Tab');
	await keep.click();
	const dialog = page.getByRole('dialog', { name: 'Keep these settings in “Mine”?' });
	await expect(dialog.getByRole('listitem')).toHaveText(['Desk']);
	await dialog.getByRole('button', { name: 'Keep them' }).click();
	await expect(keep).toBeHidden();
	expect((await saved(request)).waves).toMatchObject({ speed: 2 });
	await expect
		.poll(async () => JSON.stringify((await light(request, DESK)).effect))
		.toContain('"waves_speed":2');
});

test('nobody loses work because the effect is removed meanwhile', async ({ page, request }) => {
	await page.goto(`/#/effect-editor/${SHELF}/${mine}`);
	await page.getByRole('button', { name: 'Show the layers' }).click();
	await page.getByRole('button', { name: 'Hide Waves' }).click();
	await expect(page.getByText('Shelf strip is dark: no layer shows.')).toBeVisible();
	await run(request, SHELF, 'rainbow');
	expect(await request.delete(`/api/v2/effect-definitions/${mine}`)).toBeOK();
	await expect(page.getByText('Shelf strip does something else now.')).toBeVisible();
	await page.getByRole('button', { name: 'Save as new…' }).click();
	await page.getByRole('textbox', { name: 'Name' }).fill('Rescued');
	await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click();
	// It was on no light, so it leads to where the effects are.
	await expect(page.getByRole('heading', { name: 'Rescued', exact: true })).toBeVisible();
});
