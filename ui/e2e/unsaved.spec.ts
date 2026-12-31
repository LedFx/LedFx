import type { Locator, Page } from '@playwright/test';
import { expect, PANEL, read, ROOM, SHELF, test, choose } from './fixtures/ledfx';
import { addScene, removeScene } from './fixtures/scenes';
import { m } from '../src/lib/paraglide/messages.js';

const WARNING = m.save_form_changed_elsewhere();
const question = (page: Page) => page.getByRole('dialog', { name: 'Leave without saving?' });

test('asks before a link, Back or a reload loses what is typed', async ({ page, request }) => {
	await page.goto('/#/devices');
	await page.getByRole('link', { name: 'Shelf strip' }).first().click();
	const name = page
		.getByRole('form', { name: 'Device settings' })
		.getByRole('textbox', { name: 'Name' });
	const save = page.getByRole('button', { name: 'Save' }).first();
	await name.fill('Shelf');
	await expect(save).toBeEnabled();
	await name.fill('Shelf strip');
	await name.press('Tab');
	await expect(save).toBeDisabled();

	await name.fill('Shelf');
	const address = page.url();
	const entries = await page.evaluate(() => history.length);

	await page.goBack();
	await question(page).getByRole('button', { name: 'Stay' }).click();
	await expect(page).toHaveURL(address);
	await expect(name).toHaveValue('Shelf');
	expect(await page.evaluate(() => history.length)).toBe(entries);

	await page.getByRole('link', { name: 'Scenes' }).first().click();
	await question(page).getByRole('button', { name: 'Stay' }).click();
	await expect(page).toHaveURL(address);
	await expect(name).toHaveValue('Shelf');

	// The browser's own question.
	const asked = page.waitForEvent('dialog');
	await page.evaluate(() => void setTimeout(() => location.reload()));
	const native = await asked;
	expect(native.type()).toBe('beforeunload');
	await native.dismiss();
	await expect(name).toHaveValue('Shelf');

	await page.getByRole('link', { name: 'Scenes' }).first().click();
	await question(page).getByRole('button', { name: 'Leave' }).click();
	await expect(page.getByRole('heading', { name: 'Scenes', level: 1 })).toBeVisible();
	await page.goBack();
	await expect(name).toHaveValue('Shelf strip');
	await page.goBack();
	await expect(page).toHaveURL(/#\/devices$/);
	await expect(question(page)).toBeHidden();
	expect((await read(request, '/api/v2/devices'))[0].config.name).toBe('Shelf strip');
});

test('a link during a save waits for it, and asks only when LedFx refuses', async ({
	page,
	request
}) => {
	await page.goto('/#/devices');
	await page.getByRole('link', { name: 'Shelf strip' }).first().click();
	const form = page.getByRole('form', { name: 'Device settings' });
	const name = form.getByRole('textbox', { name: 'Name' });
	const menu = page.getByRole('navigation', { name: 'Main' });
	const title = (name: string) => page.getByRole('heading', { name, level: 1 });

	// A slow LedFx: it has the change, and tells everybody, before the answer is here.
	let answer = () => {};
	let isRefused = false;
	await page.route('**/api/v2/devices/*', async (route) => {
		if (route.request().method() !== 'PATCH') return route.continue();
		const response = isRefused ? undefined : await route.fetch();
		await new Promise<void>((resolve) => (answer = resolve));
		await route.fulfill(response ? { response } : { status: 500, json: {} });
	});
	const saveAndGo = async (typed: string) => {
		await name.fill(typed);
		await form.getByRole('button', { name: 'Save' }).click();
		await expect(form.getByRole('button', { name: 'Saving…' })).toBeVisible();
		if (!isRefused) await expect(title(typed)).toBeVisible();
		await menu.getByRole('link', { name: 'Scenes' }).click();
		await expect(page).toHaveURL(/#\/devices\/./);
		await expect(question(page)).toBeHidden();
	};

	isRefused = true;
	await saveAndGo('Shelf');
	answer();
	await question(page).getByRole('button', { name: 'Stay' }).click();
	await expect(name).toHaveValue('Shelf');

	isRefused = false;
	await saveAndGo('Shelf at the wall');
	answer();
	await expect(title('Scenes')).toBeVisible();
	await expect(question(page)).toBeHidden();
	await page.goBack();
	await expect(name).toHaveValue('Shelf at the wall');

	await page.unroute('**/api/v2/devices/*');
	const [{ id }] = await read(request, '/api/v2/devices');
	await request.patch(`/api/v2/devices/${id}`, { data: { config: { name: 'Shelf strip' } } });
});

test('a device that is added at last leaves somebody on the page they went to', async ({
	page,
	request
}) => {
	let answer = () => {};
	await page.route('**/api/v2/devices', async (route) => {
		if (route.request().method() !== 'POST') return route.continue();
		const response = await route.fetch();
		await new Promise<void>((resolve) => (answer = resolve));
		await route.fulfill({ response });
	});
	await page.goto('/#/add-device/dummy');
	await page.getByRole('textbox', { name: 'Name' }).fill('Slow strip');
	await page.getByRole('spinbutton', { name: 'Number of LEDs' }).fill('30');
	await page.getByRole('button', { name: 'Add', exact: true }).click();
	await page
		.getByRole('navigation', { name: 'Main' })
		.getByRole('link', { name: 'Scenes' })
		.click();
	await question(page).getByRole('button', { name: 'Leave' }).click({ timeout: 10_000 });
	const scenes = page.getByRole('heading', { name: 'Scenes', level: 1 });
	await expect(scenes).toBeVisible();

	const answered = page.waitForResponse((each) => each.request().method() === 'POST');
	answer();
	await (await answered).finished();
	await page.waitForTimeout(500); // for the page that must not open
	await expect(scenes).toBeVisible();
	await page.goto('/#/devices');
	await expect(page.getByRole('link', { name: 'Slow strip' }).first()).toBeVisible();

	const added = (await read(request, '/api/v2/devices')).find(
		({ config }: { config: { name: string } }) => config.name === 'Slow strip'
	);
	await request.delete(`/api/v2/devices/${added.id}`);
});

test('Back closes a dialog, and leaves the page only without one', async ({ page }) => {
	const title = (name: string) => page.getByRole('heading', { name, level: 1 });
	await page.goto('/#/devices');
	await expect(title('Devices')).toBeVisible();
	// In Firefox a link to the page one is on took away what Back goes by.
	const menu = page.getByRole('navigation', { name: 'Main' });
	await menu.getByRole('link', { name: 'Devices' }).click();
	await page.goto(`/#/light-settings/${SHELF}`);
	const more = page.getByRole('button', { name: 'More for “Shelf strip”' });
	await choose(page, 'Shelf strip', 'Duplicate…');
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('textbox', { name: 'Name' }).fill('Stairs');

	await page.goBack();
	await expect(dialog).toBeHidden();
	await expect(page).toHaveURL(/#\/light-settings\//);
	await expect(more).toBeFocused();

	// The question about unsaved changes is one too: Back says "Stay".
	const name = page.getByRole('textbox', { name: 'Name' }).first();
	await name.fill('Shelf');
	await page.goBack();
	await expect(question(page)).toBeVisible();
	await page.goBack();
	await expect(question(page)).toBeHidden();
	await expect(name).toHaveValue('Shelf');

	await name.fill('Shelf strip');
	await name.press('Tab');
	await page.goBack();
	await expect(title('Devices')).toBeVisible();
});

test('Back closes a menu and a color picker, and then leaves the page', async ({
	page,
	request
}) => {
	const effect = `/api/v2/virtuals/${SHELF}/effect`;
	await request.put(effect, { data: { type: 'energy', config: {} } });
	await page.goto('/#/');
	await page.getByRole('link', { name: 'Shelf strip', exact: true }).click();

	await page.getByRole('button', { name: 'More for “Shelf strip”' }).click();
	await expect(page.getByRole('menu')).toBeVisible();
	await page.goBack();
	await expect(page.getByRole('menu')).toBeHidden();

	const color = page.getByRole('button', { name: 'Color of the bass', exact: true });
	await color.click();
	await expect(page.getByRole('dialog')).toBeVisible();
	await page.goBack();
	await expect(page.getByRole('dialog')).toBeHidden();
	await expect(color).toBeFocused();
	await expect(page).toHaveURL(/#\/lights\//);

	await page.goBack();
	await expect(page.getByRole('heading', { name: 'Lights', level: 1 })).toBeVisible();
	await request.put(effect, { data: { type: 'rainbow' } });
});

// In Firefox such a link takes away what the page keeps in the history.
test('the menu’s link to the page one is on leaves the way back as it was', async ({ page }) => {
	const menu = page.getByRole('navigation', { name: 'Main' });
	const title = (name: string) => page.getByRole('heading', { name, level: 1 });
	await page.goto('/#/devices');
	for (const name of ['Scenes', 'Settings', 'Settings']) {
		await menu.getByRole('link', { name }).click();
		await expect(title(name)).toBeVisible();
	}
	const form = page.getByRole('form', { name: 'LedFx settings' });
	await form.getByRole('button', { name: 'Advanced' }).click();
	await form.getByRole('switch', { name: 'One transition for all lights' }).click();
	for (const answer of ['Stay', 'Leave']) {
		await page.goBack();
		await question(page).getByRole('button', { name: answer }).click();
	}
	await expect(title('Scenes')).toBeVisible();
	await expect(page).toHaveURL(/#\/scenes$/);
});

test('a new device counts once something is typed, and saving it asks nothing', async ({
	page,
	request
}) => {
	const before = await read(request, '/api/v2/devices');
	await page.goto('/#/add-device/dummy');
	const form = page.getByRole('form', { name: 'Device settings' });
	const name = form.getByRole('textbox', { name: 'Name' });
	await expect(name).toBeVisible();
	await page.getByRole('link', { name: 'Devices' }).first().click();
	await expect(page.getByRole('heading', { name: 'Devices', level: 1 })).toBeVisible();

	await page.goBack();
	await name.fill('Spare');
	await page.getByRole('link', { name: 'Devices' }).first().click();
	await question(page).getByRole('button', { name: 'Stay' }).click();
	const pixels = form.getByRole('spinbutton', { name: 'Number of LEDs' });
	await pixels.fill('10');
	await pixels.press('Tab');
	await form.getByRole('button', { name: 'Add' }).click();
	await expect(page.getByRole('heading', { name: 'Spare', level: 1 })).toBeVisible();
	await expect(question(page)).toBeHidden();

	const added = (await read(request, '/api/v2/devices')).filter(
		({ id }: { id: string }) => !before.some((each: { id: string }) => each.id === id)
	);
	for (const { id } of added) await request.delete(`/api/v2/devices/${id}`);
});

/** Notes whether the warning was ever there, however briefly. */
const watch = (form: Locator) =>
	form.evaluate((element, warning) => {
		new MutationObserver(() => {
			if (element.textContent?.includes(warning)) element.dataset.warned = 'yes';
		}).observe(element, { subtree: true, childList: true, characterData: true });
	}, WARNING);

/** Changes a list, has it changed elsewhere, takes the newer one, then changes and saves it. */
async function meet(form: Locator, change: () => Promise<void>, elsewhere: () => Promise<unknown>) {
	const warning = form.getByText(WARNING);
	await change();
	await expect(warning).toBeHidden();
	await elsewhere();
	await expect(warning).toBeVisible();
	await form.getByRole('button', { name: 'Discard' }).click();
	await expect(warning).toBeHidden();

	await change();
	await watch(form);
	const save = form.getByRole('button', { name: 'Save' });
	await save.click();
	await expect(save).toBeDisabled();
	await expect(form).not.toHaveAttribute('data-warned');
}

test('says when somebody else changed a list that has changes of one’s own', async ({
	page,
	request
}) => {
	const scene = await addScene(request, 'Calm', SHELF, 'rainbow');
	const data = { name: 'Friday', items: [{ scene_id: scene }] };
	const playlist = await (await request.post('/api/v2/playlists', { data })).json();
	await page.goto(`/#/playlists/${playlist.id}`);
	const scenes = page.getByRole('form', { name: 'Scenes of the playlist' });
	const seconds = scenes.getByRole('spinbutton', { name: 'Scene 1: seconds' });
	let time = 40;
	await meet(
		scenes,
		async () => {
			await seconds.fill(String(time++));
			await seconds.press('Tab');
		},
		() =>
			request.patch(`/api/v2/playlists/${playlist.id}`, {
				data: { items: [{ scene_id: scene, duration_ms: 70_000 }] }
			})
	);
	await request.delete(`/api/v2/playlists/${playlist.id}`);
	await removeScene(request, scene);
});

test('says so for the parts of a light and where its LEDs are', async ({ page, request }) => {
	const at = `/api/v2/virtuals/${ROOM}`;
	const { segments, config } = await read(request, at);
	const restore = () => request.patch(at, { data: { segments, config: { rows: config.rows } } });
	const elsewhere = () => request.patch(at, { data: { segments: segments.slice(0, 1) } });

	await page.goto(`/#/light-settings/${ROOM}`);
	const parts = page.getByRole('form', { name: 'LEDs' });
	await meet(parts, () => parts.getByRole('button', { name: 'Add a part' }).click(), elsewhere);
	await restore();

	await page.goto(`/#/light-layout/${ROOM}`);
	const layout = page.getByRole('form', { name: 'Where the LEDs are' });
	const add = async () => {
		await page.getByRole('button', { name: 'Add' }).click();
		await page.getByRole('menuitem', { name: 'Panel' }).click();
	};
	await meet(layout, add, elsewhere);
	await restore();
	expect((await read(request, `/api/v2/virtuals/${PANEL}`)).segments).toHaveLength(1);
});
