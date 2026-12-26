import { DESK, expect, PANEL, read, SHELF, test } from './fixtures/ledfx';
import { addScene, removeScene, startScene } from './fixtures/scenes';

const PIXEL = Buffer.from('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7', 'base64');

test('playlists show before there is a scene, and say that they need one', async ({ page }) => {
	await page.goto('/#/scenes');
	const playlists = page.getByRole('region', { name: 'Playlists' });
	await expect(playlists).toContainText('Save a scene first.');
	await expect(playlists.getByRole('button', { name: 'New playlist' })).toBeHidden();
});

test('save the lights as a scene, get them back, change it, remove it', async ({
	page,
	request
}) => {
	const effect = `/api/v2/virtuals/${PANEL}/effect`;
	const { type, config } = await (await request.get(effect)).json();
	const change = (next: string) => request.put(effect, { data: { type: next } });

	await page.goto('/#/');
	await page.getByRole('button', { name: 'Save as scene' }).click();
	const dialog = page.getByRole('dialog');
	// What was picked is forgotten with the dialog.
	await dialog.getByRole('checkbox', { name: 'Shelf strip' }).click();
	await dialog.getByRole('button', { name: 'Cancel' }).click();
	await expect(dialog).toBeHidden();
	await page.getByRole('button', { name: 'Save as scene' }).click();
	await expect(dialog.getByRole('checkbox', { name: 'Shelf strip' })).toBeChecked();
	await dialog.getByRole('textbox', { name: 'Name' }).fill('Evening');
	await dialog.getByRole('checkbox', { name: 'Whole room' }).click();
	// The scene is there before the dialog has faded, and its name is no other's.
	const said = await dialog.getByRole('status').evaluateHandle((status) => {
		const texts: string[] = [];
		const listen = () => texts.push(status.textContent!.trim());
		new MutationObserver(listen).observe(status, {
			childList: true,
			characterData: true,
			subtree: true
		});
		return texts;
	});
	await dialog.getByRole('button', { name: 'Save' }).click();
	await expect(dialog).toBeHidden();
	expect((await said.jsonValue()).filter(Boolean)).toEqual([]);

	await page.getByRole('link', { name: 'Scenes' }).click();
	const evening = page.getByRole('button', { name: 'Evening', exact: true });
	await expect(evening).toHaveAttribute('aria-pressed', 'true');
	await expect(page.getByRole('article')).toContainText('Shelf strip');
	await expect(page.getByRole('article')).not.toContainText('Whole room');

	// Something else happens to a light, and the scene brings it back.
	await change('single_color');
	await expect(evening).toHaveAttribute('aria-pressed', 'false');
	await evening.click();
	await expect(evening).toHaveAttribute('aria-pressed', 'true');

	// Put the lights as they are now in it.
	await change('energy');
	await expect(evening).toHaveAttribute('aria-pressed', 'false');
	await page.getByRole('button', { name: 'More for “Evening”' }).click();
	await page.getByRole('menuitem', { name: 'Change to' }).click();
	await expect(dialog.getByRole('checkbox', { name: 'Whole room' })).not.toBeChecked();
	await dialog.getByRole('button', { name: 'Save' }).click();
	await expect(evening).toHaveAttribute('aria-pressed', 'true');

	await page.getByRole('button', { name: 'More for “Evening”' }).click();
	await page.getByRole('menuitem', { name: 'Rename' }).click();
	await dialog.getByRole('textbox', { name: 'Name' }).fill('Night');
	await dialog.getByRole('button', { name: 'Save' }).click();
	await expect(page.getByRole('button', { name: 'Night', exact: true })).toBeVisible();

	// A second one can't have the same name.
	await page.getByRole('button', { name: 'Save as scene' }).click();
	await dialog.getByRole('textbox', { name: 'Name' }).fill('night');
	await expect(dialog.getByRole('status')).toHaveText('This name is taken.');
	await expect(dialog.getByRole('button', { name: 'Save' })).toBeDisabled();
	await dialog.getByRole('button', { name: 'Cancel' }).click();

	// Nor can another be renamed to it, and one can keep its own.
	const other = await addScene(request, 'Dawn', SHELF, 'rain');
	await page.getByRole('button', { name: 'More for “Dawn”' }).click();
	await page.getByRole('menuitem', { name: 'Rename' }).click();
	await expect(dialog.getByRole('button', { name: 'Save' })).toBeEnabled();
	await dialog.getByRole('textbox', { name: 'Name' }).fill('NIGHT');
	await expect(dialog.getByRole('status')).toHaveText('This name is taken.');
	await expect(dialog.getByRole('button', { name: 'Save' })).toBeDisabled();
	await dialog.getByRole('button', { name: 'Cancel' }).click();
	await removeScene(request, other);

	await page.getByRole('button', { name: 'More for “Night”' }).click();
	await page.getByRole('menuitem', { name: 'Remove' }).click();
	await dialog.getByRole('button', { name: 'Remove' }).click();
	await expect(page.getByRole('heading', { name: 'No scenes yet' })).toBeVisible();
	await request.put(effect, { data: { type, config } });
});

test('says which lights a scene missed, and what goes when it is removed', async ({
	page,
	request
}) => {
	await page.goto('/#/scenes');
	// It shows without the page being loaded again.
	const id = await addScene(request, 'Late', DESK, 'rainbow');
	const late = page.getByRole('button', { name: 'Late', exact: true });
	await expect(late).toBeVisible();

	const other = await addScene(request, 'Early', SHELF, 'rain');
	const items = [{ scene_id: id }];
	await request.post('/api/v2/playlists', { data: { name: 'Encore', items } });
	const both = { name: 'Friday', items: [...items, { scene_id: other }] };
	const friday = await (await request.post('/api/v2/playlists', { data: both })).json();
	await expect(page.getByRole('button', { name: 'Encore', exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'More for “Late”' }).click();
	await page.getByRole('menuitem', { name: 'Remove' }).click();
	const dialog = page.getByRole('dialog');
	await expect(dialog.getByRole('listitem')).toHaveText([
		'The playlist “Encore” has no other scene, and is removed with it.',
		'The playlist “Friday” stays, without this scene.'
	]);
	await dialog.getByRole('button', { name: 'Cancel' }).click();

	const not_set = [{ virtual_id: DESK, reason: 'Its effect is gone.' }];
	await page.route('**/activate', (route) =>
		route.fulfill({ json: { not_set, switched_off: [] } })
	);
	await late.click();
	await expect(page.getByText('“Late” started, but not everywhere')).toBeVisible();
	await expect(page.getByText('Desk: Its effect is gone.')).toBeVisible();
	await request.delete(`/api/v2/playlists/${friday.id}`);
	await removeScene(request, id);
	await removeScene(request, other);
	await expect(page.getByRole('heading', { name: 'No scenes yet' })).toBeVisible();
});

test('scenes are read again when one is on no more, not at each change of a light', async ({
	page,
	request
}) => {
	const effect = `/api/v2/virtuals/${SHELF}/effect`;
	const id = await addScene(request, 'Calm', SHELF, 'rainbow');
	await startScene(request, id);
	await page.goto('/#/scenes');
	const calm = page.getByRole('button', { name: 'Calm', exact: true });
	await expect(calm).toHaveAttribute('aria-pressed', 'true');

	const reads = { scenes: 0, virtuals: 0 };
	page.on('request', (asked) => {
		const { pathname } = new URL(asked.url());
		if (pathname === '/api/v2/scenes') reads.scenes++;
		if (pathname === '/api/v2/virtuals') reads.virtuals++;
	});
	// Another light than the scene's.
	for (const brightness of [0.5, 0.6, 0.7]) {
		const data = { type: 'rainbow', config: { brightness } };
		const before = reads.virtuals;
		await request.put(`/api/v2/virtuals/${DESK}/effect`, { data });
		await expect.poll(() => reads.virtuals).toBeGreaterThan(before);
	}
	await page.waitForTimeout(500); // LedFx tells of a scene up to a quarter of a second later
	expect(reads.scenes).toBe(0);

	await request.put(effect, { data: { type: 'single_color' } });
	await expect(calm).toHaveAttribute('aria-pressed', 'false');
	await removeScene(request, id);
	await request.delete(`/api/v2/virtuals/${DESK}/effect`);
	await request.put(effect, { data: { type: 'rainbow' } });
});

test('the picture of a scene has a stripe for a light that goes dark', async ({
	page,
	request
}) => {
	const effect = { type: 'single_color', config: { color: '#ff0000' } };
	const virtuals = [
		{ virtual_id: SHELF, action: 'activate', effect },
		{ virtual_id: DESK, action: 'stop' }
	];
	const made = await request.post('/api/v2/scenes', { data: { name: 'Half', virtuals } });
	expect(made).toBeOK();
	await page.goto('/#/scenes');
	const card = page.getByRole('article').filter({ hasText: 'Half' });
	const lit = card.locator('[style*=background]');
	const heightOf = async (part: typeof card) => (await part.boundingBox())!.height;
	const whole = await heightOf(lit.locator('..'));
	expect((await heightOf(lit)) / whole).toBeLessThan(0.55);
	await removeScene(request, (await made.json()).id);
});

test('a scene shows the picture that somebody chose for it, and it can be changed and taken away', async ({
	page,
	request
}) => {
	const id = await addScene(request, 'Skull party', PANEL, 'rainbow');
	const image = async () => (await read(request, `/api/v2/scenes/${id}`)).image;
	const give = (image: string) => request.patch(`/api/v2/scenes/${id}`, { data: { image } });
	const card = page.getByRole('article').filter({ hasText: 'Skull party' });
	const picture = card.locator('img');
	const isShown = () =>
		expect
			.poll(() => picture.evaluate((img: HTMLImageElement) => img.naturalWidth).catch(() => 0))
			.toBeGreaterThan(0);

	// As the classic page writes it.
	await give('image:builtin://skull.gif');
	await page.goto('/#/scenes');
	await isShown();
	await expect(picture).toHaveAttribute('src', /skull\.gif/);
	await page.goto('/#/live');
	await expect(page.getByRole('button', { name: 'Skull party' }).locator('img')).toBeVisible();
	await page.goto('/#/scenes');

	const choose = async () => {
		await card.getByRole('button', { name: 'More for “Skull party”' }).click();
		await page.getByRole('menuitem', { name: 'Picture…' }).click();
	};
	await choose();
	const dialog = page.getByRole('dialog', { name: 'Choose a picture' });
	const theirs = dialog.getByRole('region', { name: 'From LedFx' });
	await expect(theirs.getByRole('button', { name: 'Burning skull' })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	await theirs.getByRole('button', { pressed: false }).first().click();
	await expect.poll(image).toMatch(/^image:builtin:(?!.*skull)/);
	await expect(theirs.getByRole('button', { name: 'Burning skull' })).toHaveAttribute(
		'aria-pressed',
		'false'
	);
	await dialog.getByRole('button', { name: 'What its lights show' }).click();
	await expect.poll(image).toBe('Wallpaper');
	await page.keyboard.press('Escape');
	await expect(dialog).toBeHidden();
	await expect(picture).toBeHidden();

	// Another picture takes the place of one, wherever the scene shows.
	const upload = () => {
		const multipart = {
			path: 'party.gif',
			overwrite: 'true',
			file: { name: 'party.gif', mimeType: 'image/gif', buffer: PIXEL }
		};
		return request.post('/api/v2/assets', { multipart });
	};
	await upload();
	await give('image:file:///party.gif');
	await page.goto('/#/live');
	const tile = page.getByRole('button', { name: 'Skull party' }).locator('img');
	await expect(tile).toHaveAttribute('src', /party\.gif/);
	const first = await tile.getAttribute('src');
	await upload();
	await expect(tile).not.toHaveAttribute('src', first!);
	await expect(tile).toBeVisible();
	await request.delete('/api/v2/assets?path=party.gif');
	await expect(tile).toBeHidden();
	await page.goto('/#/scenes');

	// One that LedFx can't give leaves what the lights show.
	const asked = page.waitForResponse(/thumbnail\?.*gone\.png/);
	await give('image:file:///gone.png');
	expect((await asked).ok()).toBe(false);
	await expect(picture).toBeHidden();
	await removeScene(request, id);
});
