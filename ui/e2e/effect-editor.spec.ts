import type { APIRequestContext, Locator, Page } from '@playwright/test';
import { DESK, expect, lights, read, SHELF, test } from './fixtures/ledfx';

const drafts = (request: APIRequestContext) => read(request, '/api/v2/effect-drafts');
const light = async (request: APIRequestContext, id: string) =>
	(await lights(request)).find((each) => each.id === id)!;
const run = (request: APIRequestContext, id: string, type: string) =>
	request.put(`/api/v2/virtuals/${id}/effect`, { data: { type } });
/** From an address, so the light doesn't show it until somebody asks for that. */
async function open(page: Page, light = 'Shelf strip', id = SHELF) {
	await page.goto(`/#/effect-editor/${id}/${mine}`);
	await page.getByRole('button', { name: `Show it on “${light}”` }).click();
	await expect(page.getByText(`“${light}” is trying this out`)).toBeVisible();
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
const undo = (page: Page) => page.getByRole('button', { name: /^Undo/ });

let mine: string;
/** What is saved, by the type of its node. */
async function saved(request: APIRequestContext, id = mine) {
	const { definition } = await read(request, `/api/v2/effects/${id}`);
	const nodes: { type: string; params?: Record<string, unknown> }[] = definition.nodes;
	return Object.fromEntries(nodes.map(({ type, params }) => [type, params]));
}

test.beforeEach(async ({ request }) => {
	const recipes = await read(request, '/api/v2/effect-recipes');
	const { definition } = recipes.find(({ id }: { id: string }) => id === 'bass-wave');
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
	await page.getByRole('link', { name: 'Change its layers' }).click();
	await expect(page.getByRole('heading', { name: 'Mine', level: 1 })).toBeFocused();
	await expect(page.getByText('“Shelf strip” is trying this out')).toBeVisible();
	await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();

	// Somebody else sees it on the light, whose own effect stays what it is.
	const elsewhere = await context.newPage();
	await elsewhere.goto(`/#/lights/${SHELF}`);
	await expect(elsewhere.getByText('Somebody is trying something out')).toBeVisible();
	expect((await light(request, SHELF)).effect?.type).toBe(mine);

	await page.getByRole('button', { name: 'Show the layers' }).click();
	await page.getByRole('button', { name: 'Add a layer' }).click();
	await page.getByRole('menuitem', { name: /^Sparks/ }).click();
	const settings = page.getByRole('region', { name: 'Settings for “Sparks”' });
	const steady = settings.getByRole('spinbutton', { name: 'Steady sparks' });
	await steady.fill('0.5');
	await steady.press('Tab');
	const drawn = async () => JSON.stringify((await drafts(request))[0]?.definition);
	await expect.poll(drawn).toContain('"rate":0.5');

	// Undo takes back one thing at a time, and says which.
	await expect(undo(page)).toHaveAccessibleName('Undo: Steady sparks of “Sparks”');
	await undo(page).click();
	await expect(undo(page)).toHaveAccessibleName('Undo: add “Sparks”');
	await page.getByRole('button', { name: /^Redo/ }).click();
	await expect(steady).toHaveValue('0.5');

	// Nothing is lost without asking, nor saved without being told to.
	expect(await saved(request)).not.toHaveProperty('sparks');
	await page.getByRole('link', { name: 'Shelf strip' }).click();
	await page.getByRole('dialog').getByRole('button', { name: 'Stay' }).click();
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
	await expect(page.getByText('“Shelf strip” is running it now.')).toBeVisible();
	expect((await saved(request)).sparks).toMatchObject({ rate: 0.5 });
	await expect(elsewhere.getByText('Somebody is trying something out')).toBeHidden();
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
	await page.getByRole('button', { name: /^Blank/ }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('combobox', { name: 'Light' }).click();
	await page.getByRole('option', { name: 'Shelf strip' }).click();
	await dialog.getByRole('button', { name: 'Start' }).click();
	await expect(page.getByRole('heading', { name: 'New effect', level: 1 })).toBeVisible();
	await expect(page.getByText('“Shelf strip” is dark: no layer is showing.')).toBeVisible();
	const save = page.getByRole('button', { name: 'Save', exact: true });
	await expect(save).toBeDisabled();

	await page.getByRole('button', { name: 'Add a layer' }).click();
	await page.getByRole('menuitem', { name: /^Waves/ }).click();
	const preview = page.getByLabel('Live preview of “Shelf strip”');
	await expect.poll(() => colorsIn(preview)).toBeGreaterThan(5);
	expect(await own()).toHaveLength(1); // the one of every test
	expect((await light(request, SHELF)).effect?.type).toBe(mine);

	// A reload keeps it, and leaves the light alone.
	page.on('dialog', (native) => void native.accept());
	await page.reload();
	await expect(page.getByText('Your unsaved changes to “New effect” are back.')).toBeVisible();
	await expect(page.getByText('Not tried out on “Shelf strip” yet.')).toBeVisible();
	await page.getByRole('button', { name: 'Show it on “Shelf strip”' }).click();
	await expect(page.getByText('“Shelf strip” is trying this out')).toBeVisible();

	await save.click();
	const name = page.getByRole('dialog').getByRole('textbox', { name: 'Name' });
	await expect(name).toHaveValue('New effect');
	await name.fill('Ripples');
	await name.press('Enter');
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
	const made = (await own()).find(({ name }: { name: string }) => name === 'Ripples');
	expect(Object.keys(await saved(request, made.id))).toContain('waves');
	await expect.poll(async () => (await light(request, SHELF)).effect?.type).toBe(made.id);

	// The next one starts from nothing again.
	await page.goto(`/#/effect-editor/${SHELF}`);
	await expect(page.getByText('There are no layers.')).toBeVisible();
	await expect(page.getByText('are back.')).toBeHidden();
});

test('chooses which settings every light offers', async ({ page, request }) => {
	await page.goto(`/#/effect-editor/${SHELF}`);
	const add = async (name: RegExp) => {
		await page.getByRole('button', { name: 'Add a layer' }).click();
		await page.getByRole('menuitem', { name }).click();
	};
	await add(/^Waves/);
	await add(/^Sparks/);
	const button = page.getByRole('button', { name: 'Choose settings to show…' });
	const none = page.getByText('None yet, so a light running this has nothing to adjust.');
	await expect(none).toBeVisible();
	await button.click();
	const dialog = page.getByRole('dialog', { name: 'Settings to show on the light' });
	const box = (name: string) => dialog.getByRole('checkbox', { name, exact: true });
	for (const name of ['Width Waves', 'Colors Waves', 'Colors Sparks']) await box(name).click();
	await dialog.getByRole('button', { name: 'Done' }).click();
	await expect(dialog).toBeHidden();
	await expect(button).toBeFocused();
	await expect(none).toBeHidden();

	// Two of one name say which layer they are of.
	await page.getByRole('button', { name: 'Show fewer settings' }).click();
	await expect(page.getByRole('spinbutton', { name: 'Width' })).toBeVisible();
	await expect(page.getByText('Colors of Sparks')).toBeVisible();
	await button.click();
	await expect(box('Width Waves')).toBeChecked();
	await box('Colors Sparks').click();
	await dialog.getByRole('button', { name: 'Done' }).click();
	await expect(page.getByText('Colors of Sparks')).toBeHidden();
	await expect(undo(page)).toHaveAccessibleName('Undo: the settings on the light');
	await page.getByRole('button', { name: 'Show it on “Shelf strip”' }).click();
	await expect(page.getByText('“Shelf strip” is trying this out')).toBeVisible();

	await page.getByRole('button', { name: 'Save', exact: true }).click();
	await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
	const width = page.getByRole('spinbutton', { name: 'Width' });
	await width.fill('70');
	await width.press('Tab');
	const config = async () => (await light(request, SHELF)).effect?.config ?? {};
	await expect.poll(async () => Object.values(await config())).toContain(0.7);
	expect(await config()).toHaveProperty('gradient'); // where the colors of an album go
	await expect(page.getByRole('button', { name: /^Colors of Waves/ })).toBeVisible();
});

test('a light offers no more settings than LedFx takes', async ({ page }) => {
	await page.goto(`/#/effect-editor/${SHELF}`);
	for (let i = 0; i < 4; i++) {
		await page.getByRole('button', { name: 'Add a layer' }).click();
		await page.getByRole('menuitem', { name: /^Waves/ }).click();
	}
	await page.getByRole('button', { name: 'Choose settings to show…' }).click();
	const dialog = page.getByRole('dialog', { name: 'Settings to show on the light' });
	const done = dialog.getByRole('button', { name: 'Done' });
	const boxes = dialog.getByRole('checkbox');
	for (let i = 0; i < 25; i++) await boxes.nth(i).click();
	await expect(dialog.getByRole('alert')).toHaveText(
		'A light can show at most 24 settings. Untick some.'
	);
	await expect(done).toBeDisabled();
	await boxes.first().click();
	await expect(dialog.getByRole('alert')).toBeHidden();
	await done.click();
	await expect(dialog).toBeHidden();
	await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeEnabled();
});

test('a setting follows the sound, or a formula that LedFx checks', async ({ page, request }) => {
	await open(page);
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
	await expect(
		page.getByText('“Shelf strip” shows it as it was before this change.')
	).toBeVisible();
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

test('a test beat moves what follows the sound while no music plays, for this draft alone', async ({
	page,
	request
}) => {
	await open(page);
	const beat = page.getByRole('button', { name: 'Test beat' });
	await beat.click();
	await expect(beat).toHaveAttribute('aria-pressed', 'true');
	await expect.poll(() => drafts(request)).toMatchObject([{ sound: 'test' }]);

	// Each signal shows what LedFx makes up for it.
	await page.getByRole('button', { name: 'Follow, for Speed' }).click();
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
	const isTrying = page.getByText('“Shelf strip” is trying this out');
	await open(page);
	await run(request, SHELF, 'rainbow');
	await expect(page.getByText('“Shelf strip” is now doing something else.')).toBeVisible();
	await page.getByRole('button', { name: 'Put it on “Shelf strip” again' }).click();
	await expect(isTrying).toBeVisible();
	await page.getByRole('button', { name: 'Put back “Rainbow”' }).click();
	await expect(page.getByText('“Shelf strip” is back to its own effect.')).toBeVisible();
	// The page goes on showing what is made, now by itself.
	await expect(page.getByText('It only shows on this screen.')).toBeVisible();
	const own = page.getByLabel('Live preview of what you make');
	await expect(own).toBeVisible();
	await expect.poll(() => colorsIn(own)).toBeGreaterThan(5);
	await page.getByRole('button', { name: 'Test beat' }).click();
	await expect.poll(() => drafts(request)).toMatchObject([{ sound: 'test', virtual_id: null }]);

	// A light that is off is switched on for it.
	await page.getByRole('button', { name: 'Put it on “Shelf strip” again' }).click();
	await expect(isTrying).toBeVisible();
	await request.patch(`/api/v2/virtuals/${SHELF}`, { data: { active: false } });
	await page.getByRole('button', { name: 'Switch “Shelf strip” on' }).click();
	await expect(isTrying).toBeVisible();

	// LedFx ends one that nobody renews.
	const [draft] = await drafts(request);
	await request.delete(`/api/v2/effect-drafts/${draft.id}`);
	await expect(page.getByText('LedFx stopped trying this out')).toBeVisible();
	const again = page.getByRole('button', { name: 'Put it on “Shelf strip” again' });
	await again.focus();
	await page.keyboard.press('Enter');
	await expect(page.getByRole('button', { name: 'Put back “Rainbow”' })).toBeFocused();
	await expect(isTrying).toBeVisible();

	await page.getByRole('button', { name: 'Other light' }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('combobox', { name: 'Light' }).click();
	await page.getByRole('option', { name: 'Desk' }).click();
	await dialog.getByRole('button', { name: 'Try it there' }).click();
	await expect(page.getByText('“Desk” is trying this out')).toBeVisible();
	await expect(page.getByLabel('Live preview of “Desk”')).toBeVisible();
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
	const keep = page.getByRole('button', { name: 'Save these settings to the effect' });
	const speed = page.getByRole('spinbutton', { name: 'Speed' });
	await expect(speed).toBeVisible();
	await expect(keep).toBeHidden();
	await speed.fill('2');
	await speed.press('Tab');
	await keep.click();
	const dialog = page.getByRole('dialog', { name: 'Save these settings to “Mine”?' });
	await expect(dialog.getByRole('listitem')).toHaveText(['Desk']);
	// What somebody else sets meanwhile isn’t what was asked about.
	const config = { waves_speed: 3 };
	const url = `/api/v2/virtuals/${SHELF}/effect`;
	expect(await request.patch(url, { data: { config } })).toBeOK();
	await expect(speed).toHaveValue('3');
	await dialog.getByRole('button', { name: 'Save them' }).click();
	await expect(dialog).toBeHidden();
	await expect(keep).toBeVisible();
	expect((await saved(request)).waves).toMatchObject({ speed: 2 });
	await expect
		.poll(async () => JSON.stringify((await light(request, DESK)).effect))
		.toContain('"waves_speed":2');
});

test('nobody loses work because the effect is removed meanwhile', async ({ page, request }) => {
	await open(page);
	await page.getByRole('button', { name: 'Show the layers' }).click();
	await expect(page.getByRole('button', { name: /^Waves/ })).toBeFocused();
	await page.getByRole('button', { name: 'Hide “Waves”' }).click();
	await expect(page.getByText('“Shelf strip” is dark: no layer is showing.')).toBeVisible();
	await run(request, SHELF, 'rainbow');
	expect(await request.delete(`/api/v2/effects/${mine}`)).toBeOK();
	await expect(page.getByText('“Shelf strip” is now doing something else.')).toBeVisible();
	await expect(page.getByText('“Mine” was removed elsewhere.')).toBeVisible();
	await expect(page.getByRole('button', { name: 'Save', exact: true })).toBeDisabled();
	// Also when LedFx has let go of it, as after it started again.
	const [draft] = await drafts(request);
	await request.delete(`/api/v2/effect-drafts/${draft.id}`);
	await expect(page.getByText('LedFx stopped trying this out')).toBeVisible();
	await page.getByRole('button', { name: 'Save as new…' }).click();
	await page.getByRole('textbox', { name: 'Name' }).fill('Rescued');
	await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click();
	// It was on no light, so it leads to where the effects are.
	await expect(page.getByRole('heading', { name: 'Rescued', exact: true })).toBeVisible();
});

test('from an address, it opens without touching the light', async ({ page, request }) => {
	await page.goto(`/#/lights/${SHELF}`);
	await page.getByRole('link', { name: 'Change its layers' }).click();
	await expect(page.getByText('“Shelf strip” is trying this out')).toBeVisible();
	// The page says so before LedFx has answered. One that goes before that can't end the draft, and
	// LedFx does it after 5 s. Once it is renewed, the page knows it.
	await expect.poll(async () => (await drafts(request))[0]?.duration_s).toBe(150);
	await page.reload();
	await expect(page.getByText('Not tried out on “Shelf strip” yet.')).toBeVisible();
	await expect.poll(() => drafts(request)).toEqual([]);

	// What is changed is checked by LedFx, and still on no light.
	await page.getByRole('button', { name: 'Show the layers' }).click();
	await page.getByRole('button', { name: 'Hide “Waves”' }).click();
	await expect.poll(async () => (await drafts(request))[0]?.virtual_id).toBe(null);
	await expect(page.getByText('Not tried out on “Shelf strip” yet.')).toBeVisible();
	await expect(page.getByText('It’s dark: no layer is showing.')).toBeVisible();
	await page.getByRole('button', { name: 'Show “Waves”' }).click();
	await expect
		.poll(() => colorsIn(page.getByLabel('Live preview of what you make')))
		.toBeGreaterThan(5);
	await page.getByRole('button', { name: 'Hide “Waves”' }).click();
	await page.getByRole('button', { name: 'Show it on “Shelf strip”' }).click();
	await expect(page.getByText('“Shelf strip” is dark: no layer is showing.')).toBeVisible();
});

test('a save that LedFx had no time for can be tried again', async ({ page, request }) => {
	await run(request, SHELF, 'rainbow'); // else it asks first, as a light runs it
	await open(page);
	await page.getByRole('button', { name: 'Show the layers' }).click();
	const drafts = '**/api/v2/effect-drafts/**';
	await page.route(drafts, (route) =>
		route.fulfill({ status: 503, json: { title: 'Busy', status: 503, detail: 'LedFx is busy.' } })
	);
	const width = page.getByRole('spinbutton', { name: 'Width' });
	await width.fill('20');
	await width.press('Tab');
	await expect(page.getByText('LedFx is busy.')).toBeVisible();
	const save = page.getByRole('button', { name: 'Save', exact: true });
	await save.click();
	await expect(page.getByText('It wasn’t saved')).toBeVisible();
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
		await page.getByRole('button', { name: 'Show the layers' }).click();
		return page.getByRole('spinbutton', { name: 'Width' });
	};
	const back = (page: Page) => page.getByText('Your unsaved changes to “Mine” are back.');
	await open(page);
	const first = await widthOn(page);
	await first.fill('20');
	await first.press('Tab');
	await expect(page.getByText('Not saved', { exact: true })).toBeVisible();
	await page.close();
	await saveElsewhere(request, 0.6);

	const second = await context.newPage();
	await second.goto(address);
	await expect(back(second)).toBeVisible();
	const width = await widthOn(second);
	await expect(width).toHaveValue('20');
	// The light waits until somebody asks, and the other version isn't lost without a word.
	await expect(second.getByText('Not tried out on “Shelf strip” yet.')).toBeVisible();
	await expect(second.getByText('“Mine” was changed elsewhere meanwhile.')).toBeVisible();
	await undo(second).click();
	await expect(width).toHaveValue('60');
	await expect(second.getByText('Saved', { exact: true })).toBeVisible();

	// Whoever leaves without saving means it.
	await width.fill('30');
	await width.press('Tab');
	await second.getByRole('link', { name: 'Scenes' }).first().click();
	await second.getByRole('button', { name: 'Leave' }).click();
	await expect(second.getByRole('heading', { name: 'Scenes', level: 1 })).toBeVisible();
	await second.goto(address);
	await expect(await widthOn(second)).toHaveValue('60');
	await expect(back(second)).toBeHidden();
});

test('a link while it is saved waits for LedFx, and nothing is lost', async ({ page, request }) => {
	await run(request, SHELF, 'rainbow'); // else it asks first, as a light runs it
	await open(page);
	await page.getByRole('button', { name: 'Show the layers' }).click();
	const width = page.getByRole('spinbutton', { name: 'Width' });
	await width.fill('20');
	await width.press('Tab');
	let answer = () => {};
	let isAsked = false;
	await page.route('**/api/v2/effect-drafts/*/save', async (route) => {
		isAsked = true;
		await new Promise<void>((resolve) => (answer = resolve));
		await route.continue();
	});
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	await expect.poll(() => isAsked).toBe(true);
	await page.getByRole('link', { name: 'Scenes' }).first().click();
	await expect(page).toHaveURL(/#\/effect-editor\//);
	await expect(page.getByRole('dialog')).toBeHidden();
	answer();
	await expect(page.getByRole('heading', { name: 'Scenes', level: 1 })).toBeVisible();
	expect((await saved(request)).waves!.width).toBe(0.2);
});

test('what somebody else saved meanwhile is not lost without a word', async ({ page, request }) => {
	await open(page);
	await page.getByRole('button', { name: 'Show the layers' }).click();
	const width = page.getByRole('spinbutton', { name: 'Width' });
	await expect(width).toHaveValue('40');

	// Nothing was changed here, so the page goes on from the new one.
	await saveElsewhere(request, 0.6);
	await expect(page.getByText('This is the new version.')).toBeVisible();
	await expect(width).toHaveValue('60');
	await expect(page.getByText('Saved', { exact: true })).toBeVisible();

	await width.fill('20');
	await width.press('Tab');
	await saveElsewhere(request, 0.8);
	const newer = page.getByText('“Mine” was changed elsewhere meanwhile.');
	await expect(newer).toBeVisible();
	await expect(width).toHaveValue('20');
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	const dialog = page.getByRole('dialog', { name: 'Save “Mine”?' });
	await expect(dialog).toContainText('Somebody saved another version meanwhile.');
	await dialog.getByRole('button', { name: 'Save as new…' }).click();
	await expect(dialog).toBeHidden();
	await expect(page.getByRole('textbox', { name: 'Name' })).toHaveValue('Mine 2');
	await page.getByRole('button', { name: 'Cancel' }).click();
	expect((await saved(request)).waves).toMatchObject({ width: 0.8 });

	// The other version can be looked at, and undone.
	await page.getByRole('button', { name: 'Show that version' }).click();
	await expect(newer).toBeHidden();
	await expect(width).toHaveValue('80');
	await undo(page).click();
	await expect(width).toHaveValue('20');
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`lights/${SHELF}`));
	expect((await saved(request)).waves).toMatchObject({ width: 0.2 });
});

test('a version that is saved elsewhere while the page asks is not lost either', async ({
	page,
	request
}) => {
	await run(request, DESK, mine);
	await open(page);
	await page.getByRole('button', { name: 'Show the layers' }).click();
	await page.getByRole('button', { name: 'Hide “Waves”' }).click();
	await page.getByRole('button', { name: 'Save', exact: true }).click();
	const dialog = page.getByRole('dialog', { name: 'Save “Mine”?' });
	await expect(dialog).toContainText('This also changes it here:');
	await expect(dialog).not.toContainText('Somebody saved another version meanwhile.');
	await saveElsewhere(request, 0.7);
	await expect(dialog).toContainText('Somebody saved another version meanwhile.');
	await expect(dialog.getByRole('button', { name: 'Save as new…' })).toBeVisible();
});

test('opened in a new tab, neither tab touches the light', async ({ page, context, request }) => {
	await page.goto(`/#/lights/${SHELF}`);
	const opened = context.waitForEvent('page');
	const link = page.getByRole('link', { name: 'Change its layers' });
	await link.click({ modifiers: ['ControlOrMeta'] });
	const waits = 'Not tried out on “Shelf strip” yet.';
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
	const speed = page.getByRole('spinbutton', { name: 'Speed' });
	await expect(speed).toBeVisible();
	await page.route(`**/virtuals/${SHELF}/effect`, async (route) => {
		if (route.request().method() === 'PATCH') await new Promise((done) => setTimeout(done, 1000));
		await route.continue();
	});
	await speed.fill('2');
	await speed.press('Tab');
	await page.getByRole('link', { name: 'Change its layers' }).click();
	await expect(page.getByText('With the settings of “Shelf strip”')).toBeVisible();
	await expect(page.getByRole('spinbutton', { name: 'Speed' })).toHaveValue('2');
});

test('nothing changes while it is saved, and when that fails the work is there', async ({
	page
}) => {
	await open(page);
	await page.getByRole('button', { name: 'Show the layers' }).click();
	await page.getByRole('button', { name: 'Hide “Waves”' }).click();
	let answer = () => {};
	const held = new Promise<void>((done) => (answer = done));
	await page.route('**/effect-drafts/*/save', async (route) => {
		await held;
		await route.fulfill({ status: 500, json: {} });
	});
	const asked = page.waitForRequest('**/effect-drafts/*/save');
	const save = page.getByRole('button', { name: 'Save', exact: true });
	await save.focus();
	await page.keyboard.press('Enter');
	await asked;
	await page.keyboard.press('ControlOrMeta+z');
	answer();
	await expect(page.getByText('It wasn’t saved')).toBeVisible();
	await expect(save).toBeFocused();
	await expect(page.getByRole('button', { name: 'Show “Waves”' })).toBeVisible();
});
