import { DESK, expect, SHELF, test, read, removeAndConfirm, choose } from './fixtures/ledfx';
import { addScene, removeScene } from './fixtures/scenes';
import { m } from '../src/lib/paraglide/messages.js';

test('make a playlist, set its times, play it, skip, pause and remove it', async ({
	page,
	request
}) => {
	const [calm, party] = [
		await addScene(request, 'Calm', SHELF, 'rainbow'),
		await addScene(request, 'Party', DESK, 'rain')
	];
	const stored = async () => (await read(request, '/api/v2/playlists'))[0];

	await page.goto('/#/scenes');
	await expect(page.getByText('No playlists yet')).toBeVisible();
	await page.getByRole('button', { name: 'New playlist' }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('textbox', { name: 'Name' }).fill('Friday');
	await expect(dialog.getByRole('button', { name: 'Save' })).toBeDisabled();
	await expect(dialog.getByRole('status')).toHaveText('A playlist needs at least one scene.');
	await dialog.getByRole('checkbox', { name: 'Calm' }).click();
	await expect(dialog.getByRole('status')).toBeEmpty();
	await dialog.getByRole('checkbox', { name: 'Party' }).click();
	await dialog.getByRole('button', { name: 'Save' }).click();
	await expect(page.getByRole('heading', { name: 'Friday', level: 1 })).toBeVisible();

	const scenes = page.getByRole('form', { name: 'Scenes of the playlist' });
	const save = scenes.getByRole('button', { name: 'Save' });
	await scenes.getByRole('button', { name: 'Move scene 2 up' }).click();
	const time = scenes.getByRole('spinbutton', { name: 'Scene 1: seconds' });
	await time.fill('90');
	await time.press('Tab');
	await save.click();
	await expect(page.getByText('Saved', { exact: true })).toBeVisible();
	await expect(save).toBeDisabled();
	expect(await stored()).toMatchObject({
		items: [{ scene_id: party, duration_ms: 90_000 }, { scene_id: calm }],
		default_duration_ms: 30_000,
		mode: 'sequence'
	});

	const settings = page.getByRole('form', { name: 'Playlist settings' });
	await settings.getByRole('switch', { name: 'Shuffle' }).click();
	await settings.getByRole('textbox', { name: 'Name' }).fill('Friday night');
	await settings.getByRole('button', { name: 'Save' }).click();
	await expect(page.getByRole('heading', { name: 'Friday night', level: 1 })).toBeVisible();
	expect(await stored()).toMatchObject({ mode: 'shuffle', items: [{ scene_id: party }, {}] });
	await settings.getByRole('switch', { name: 'Shuffle' }).click();
	await settings.getByRole('button', { name: 'Save' }).click();
	await expect(settings.getByRole('button', { name: 'Save' })).toBeDisabled();

	await page.getByRole('button', { name: 'Play', exact: true }).click();
	const player = page.getByRole('region', { name: 'Playlist', exact: true });
	await expect(player).toContainText('Party');
	await expect(player).toContainText('1 of 2');
	// From here on the player has the button, as on every page.
	await expect(page.getByRole('button', { name: 'Play', exact: true })).toBeHidden();
	await expect(player.getByRole('button', { name: 'Pause the playlist' })).toBeFocused();
	await page.keyboard.press('Enter');
	await expect(player.getByRole('button', { name: 'Play the playlist' })).toBeFocused();
	expect(await read(request, '/api/v2/playlist-player')).toMatchObject({ paused: true });
	await expect(player).toContainText(/Paused at \d:\d\d \/ \d:\d\d/);
	await page.keyboard.press('Enter');
	await expect(player.getByRole('button', { name: 'Pause the playlist' })).toBeFocused();
	await expect(player).toContainText('1 of 2');
	await page.getByRole('link', { name: 'Scenes' }).first().click();
	const card = page.getByRole('button', { name: 'Friday night', exact: true });
	await expect(card).toHaveAttribute('aria-pressed', 'true');
	await player.getByRole('button', { name: 'Next scene' }).click();
	await expect(player).toContainText('2 of 2');
	await expect(player).toContainText('Calm');
	await player.getByRole('button', { name: 'Pause the playlist' }).click();
	await expect(player.getByRole('button', { name: 'Play the playlist' })).toBeVisible();
	await expect(player).toContainText('Paused');
	await expect(card).toHaveAttribute('aria-pressed', 'false');
	await card.dblclick(); // goes on, instead of starting again, and a double click is one press
	const later = () => page.waitForTimeout(600);
	await later();
	await expect(player.getByRole('button', { name: 'Pause the playlist' })).toBeVisible();
	await card.click();
	await expect(player.getByRole('button', { name: 'Play the playlist' })).toBeVisible();
	await later();
	await card.click();
	await expect(card).toHaveAttribute('aria-pressed', 'true');
	await expect(player).toContainText('2 of 2');
	await page.getByRole('link', { name: 'Lights' }).click();
	await player.getByRole('button', { name: 'Stop the playlist' }).click();
	await expect(player).toBeHidden();
	await expect(page.getByRole('heading', { name: 'Lights', level: 1 })).toBeFocused();

	// Every scene, also later ones: LedFx keeps that as an empty list, so it is never one by accident.
	await page.goBack();
	// Renamed on its card, and back.
	const rename = async (from: string, to: string) => {
		await choose(page, from, 'Rename…');
		const asks = page.getByRole('dialog', { name: `Rename “${from}”` });
		await asks.getByRole('textbox', { name: 'Name' }).fill(to);
		await asks.getByRole('button', { name: 'Save' }).click();
		await expect(page.getByRole('button', { name: `More for “${to}”` })).toBeFocused();
	};
	await rename('Friday night', 'Saturday night');
	await rename('Saturday night', 'Friday night');
	await page.getByRole('button', { name: 'More for “Friday night”' }).click();
	await page.getByRole('menuitem', { name: 'Change…' }).click();
	const removal = scenes.getByRole('button', { name: 'Remove scene 1' });
	await removal.click();
	await removal.click();
	await expect(scenes.getByText('No scenes are left.')).toBeVisible();
	await expect(save).toBeDisabled();
	await scenes.getByRole('switch', { name: 'Every scene' }).click();
	await save.click();
	await expect(save).toBeDisabled();
	expect(await stored()).toMatchObject({ every_scene: true, items: [] });

	await removeAndConfirm(page);
	await expect(page.getByText('No playlists yet')).toBeVisible();
	for (const id of [calm, party]) await removeScene(request, id);
	await request.delete(`/api/v2/virtuals/${DESK}/effect`);
});

test('says when a scene of a playlist is gone, and lets it be removed', async ({
	page,
	request
}) => {
	const calm = await addScene(request, 'Calm', SHELF, 'rainbow');
	// Only v1 still takes a scene that doesn't exist, as an old configuration can have one.
	const items = [{ scene_id: calm }, { scene_id: 'scn_gone' }];
	await request.post('/api/playlists', { data: { name: 'Old', items } });
	const [{ id, missing_scene_ids }] = await read(request, '/api/v2/playlists');
	expect(missing_scene_ids).toEqual(['scn_gone']);

	await page.goto(`/#/playlists/${id}`);
	const scenes = page.getByRole('form', { name: 'Scenes of the playlist' });
	const gone = scenes.getByText(m.playlist_scenes_gone());
	await expect(gone).toBeVisible();
	await expect(scenes.getByRole('listitem').last()).toContainText(m.shared_removed_scene());
	await scenes.getByRole('button', { name: 'Remove scene 2' }).click();
	await expect(gone).toBeHidden();
	await expect(scenes.getByRole('listitem')).toHaveCount(1);
	await scenes.getByRole('button', { name: 'Save' }).click();
	await expect(scenes.getByRole('button', { name: 'Save' })).toBeDisabled();
	expect(await read(request, `/api/v2/playlists/${id}`)).toMatchObject({
		items: [{ scene_id: calm }],
		missing_scene_ids: []
	});

	await request.delete(`/api/v2/playlists/${id}`);
	await removeScene(request, calm);
});

test('says at each setting why it can’t be saved', async ({ page, request }) => {
	const calm = await addScene(request, 'Calm', SHELF, 'rainbow');
	const data = { name: 'Times', items: [{ scene_id: calm }] };
	const { id } = await (await request.post('/api/v2/playlists', { data })).json();
	await page.goto(`/#/playlists/${id}`);

	const scenes = page.getByRole('form', { name: 'Scenes of the playlist' });
	const time = scenes.getByRole('spinbutton', { name: 'Scene 1: seconds' });
	await time.fill('0');
	await time.press('Tab');
	await expect(scenes.getByRole('alert')).toHaveText('Enter a number from 0.5 to 604,800.');
	await expect(scenes.getByRole('button', { name: 'Save' })).toBeDisabled();

	const settings = page.getByRole('form', { name: 'Playlist settings' });
	const save = settings.getByRole('button', { name: 'Save' });
	const seconds = settings.getByRole('spinbutton', { name: 'Seconds per scene' });
	for (const wrong of ['0.1', '999999999']) {
		await seconds.fill(wrong);
		await seconds.press('Tab');
		await expect(settings.getByRole('alert')).toHaveText('Enter a number from 0.5 to 604,800.');
		await expect(save).toBeDisabled();
	}
	await settings.getByRole('button', { name: 'Discard' }).click();

	// What only LedFx can tell, it says at the setting that it names.
	await settings.getByRole('button', { name: 'Advanced' }).click();
	const shortest = settings.getByRole('spinbutton', { name: 'Shortest time' });
	await shortest.fill('200');
	await shortest.press('Tab');
	await save.click();
	await expect(settings.locator('[data-field="shortest"]').getByRole('alert')).toContainText(
		'factor_min'
	);
	await expect(settings.getByText('invalid value')).toHaveCount(0);

	// And what belongs to no setting here, above the button.
	await page.route(`**/api/v2/playlists/${id}`, (route) =>
		route.request().method() === 'PATCH'
			? route.fulfill({
					status: 422,
					contentType: 'application/problem+json',
					json: {
						type: 'urn:ledfx:problem:validation',
						title: 'Validation failed',
						status: 422,
						detail: '1 invalid value(s)',
						instance: 'req-1',
						errors: [{ loc: ['body', 'image'], msg: 'No such picture', type: 'validation' }]
					}
				})
			: route.fallback()
	);
	await save.click();
	await expect(settings.getByRole('alert')).toHaveText('No such picture');
	await page.unrouteAll({ behavior: 'wait' });

	await request.delete(`/api/v2/playlists/${id}`);
	await removeScene(request, calm);
});

test('the time of a scene goes on where it was when you change pages', async ({
	page,
	request
}) => {
	const scene = await addScene(request, 'Calm', SHELF, 'rainbow');
	const made = await request.post('/api/v2/playlists', {
		data: { name: 'Friday', items: [{ scene_id: scene }], default_duration_ms: 20_000 }
	});
	const player = page.getByRole('region', { name: 'Playlist', exact: true });
	/** The part of its time that has passed, as the bar shows it. */
	const passed = () =>
		player.evaluate((element) => {
			const bar = element.getAnimations({ subtree: true }).find((a) => a instanceof CSSAnimation);
			return bar?.effect?.getComputedTiming().progress ?? 0;
		});

	await page.goto('/#/scenes');
	await page.getByRole('button', { name: 'Friday', exact: true }).click();
	await page.getByRole('button', { name: 'Show', exact: true }).click();
	await expect.poll(passed).toBeGreaterThan(0.15);
	await page.getByRole('link', { name: 'Lights' }).first().click();
	await expect(page.getByRole('heading', { name: 'Lights', level: 1 })).toBeVisible();
	expect(await passed()).toBeGreaterThan(0.15);

	await player.getByRole('button', { name: 'Stop the playlist' }).click();
	await expect(player).toBeHidden();
	await request.delete(`/api/v2/playlists/${(await made.json()).id}`);
	await removeScene(request, scene);
});

test('a playlist shows the picture that somebody chose for it, and it can be changed and taken away', async ({
	page,
	request
}) => {
	const scene = await addScene(request, 'Calm', SHELF, 'rainbow');
	const made = await request.post('/api/v2/playlists', {
		data: {
			name: 'Flame night',
			items: [{ scene_id: scene }, { scene_id: scene }],
			image: 'builtin://flame.webp'
		}
	});
	const { id } = await made.json();
	const image = async () => (await read(request, `/api/v2/playlists/${id}`)).image;
	const card = page.getByRole('article').filter({ hasText: 'Flame night' });
	const picture = card.locator('img');
	const areScenesSideBySide = () =>
		card.locator('[style*="background"]').evaluateAll((all) => {
			const [first, second] = all.map((each) => each.getBoundingClientRect());
			if (!first || !second || first.width === 0) return false;
			return first.right <= second.left && first.top === second.top;
		});
	const tile = page.getByRole('button', { name: 'Flame night' });

	await page.goto('/#/live');
	await expect(tile.locator('img')).toHaveAttribute('src', /flame\.webp/);
	await page.goto('/#/scenes');
	await expect
		.poll(() => picture.evaluate((img: HTMLImageElement) => img.naturalWidth).catch(() => 0))
		.toBeGreaterThan(0);
	await expect(picture).toHaveAttribute('src', /flame\.webp/);
	expect(await areScenesSideBySide()).toBe(false);

	await card.getByRole('button', { name: 'More for “Flame night”' }).click();
	await page.getByRole('menuitem', { name: 'Picture…' }).click();
	const dialog = page.getByRole('dialog', { name: 'Choose a picture' });
	const theirs = dialog.getByRole('region', { name: 'From LedFx' });
	const flame = theirs.getByRole('button', { name: 'Flame' });
	await expect(flame).toHaveAttribute('aria-pressed', 'true');
	await theirs.getByRole('button', { pressed: false }).first().click();
	await expect.poll(image).toMatch(/^builtin:(?!.*flame)/);
	await expect(flame).toHaveAttribute('aria-pressed', 'false');
	await expect(picture).not.toHaveAttribute('src', /flame\.webp/);
	await dialog.getByRole('button', { name: 'Its scenes side by side' }).click();
	await expect.poll(image).toBeNull();
	await page.keyboard.press('Escape');
	await expect(dialog).toBeHidden();
	await expect(picture).toBeHidden();
	await expect.poll(areScenesSideBySide).toBe(true);

	// One that LedFx can't give leaves the scenes.
	const asked = page.waitForResponse(/thumbnail\?.*gone\.png/);
	await request.patch(`/api/v2/playlists/${id}`, { data: { image: 'gone.png' } });
	expect((await asked).ok()).toBe(false);
	await expect(picture).toBeHidden();
	await expect.poll(areScenesSideBySide).toBe(true);
	await page.goto('/#/live');
	await expect(tile.locator('svg')).toBeVisible();
	await expect(tile.locator('img')).toBeHidden();
	await request.delete(`/api/v2/playlists/${id}`);
	await removeScene(request, scene);
});
