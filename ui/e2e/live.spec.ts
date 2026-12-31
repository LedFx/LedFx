import { DESK, expect, read, SHELF, test } from './fixtures/ledfx';
import { addScene, removeScene } from './fixtures/scenes';
import { m } from '../src/lib/paraglide/messages.js';

test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

test('play live: scenes, a playlist, brightness and lights off, also on a second phone', async ({
	page,
	context,
	request
}) => {
	const dinner = await addScene(request, 'Dinner', SHELF, 'gradient');
	const dance = await addScene(request, 'Dance', DESK, 'rainbow');
	const items = [{ scene_id: dinner }, { scene_id: dance }];
	const made = await request.post('/api/v2/playlists', {
		data: { name: 'Friday', items, default_duration_ms: 60_000 }
	});
	const playlist = (await made.json()).id;

	await page.goto('/#/scenes');
	await page.getByRole('link', { name: m.page_live() }).tap();
	await expect(page.getByRole('heading', { name: m.page_live(), level: 1 })).toBeFocused();
	await expect(page.getByRole('navigation')).toBeHidden(); // the screen is for the buttons
	const other = await context.newPage();
	await other.goto('/#/live');

	await page.getByRole('button', { name: 'Dance' }).tap();
	for (const phone of [page, other]) {
		await expect(phone.getByRole('button', { name: 'Dance', pressed: true })).toBeVisible();
		await expect(phone.getByRole('button', { name: 'Dinner', pressed: false })).toBeVisible();
	}

	await page.getByRole('button', { name: 'Friday' }).tap();
	const player = page.getByRole('region', { name: m.player_label(), exact: true });
	await expect(player).toContainText(m.player_place({ place: 1, count: 2, name: 'Friday' }));
	await player.getByRole('button', { name: m.player_next() }).tap();
	await expect(player).toContainText(m.player_place({ place: 2, count: 2, name: 'Friday' }));
	await player.getByRole('button', { name: m.player_stop() }).tap();
	await expect(player).toBeHidden();

	const brightness = page.getByRole('slider');
	const before = await brightness.getAttribute('aria-valuenow');
	await brightness.press('ArrowLeft');
	await expect(brightness).not.toHaveAttribute('aria-valuenow', before!);
	await expect(brightness).toHaveAttribute('aria-valuenow', '0.99');
	await expect(other.getByRole('slider')).not.toHaveAttribute('aria-valuenow', before!);
	await brightness.press('ArrowRight');
	await expect(other.getByRole('slider')).toHaveAttribute('aria-valuenow', before!);

	await page.getByRole('button', { name: m.lights_off_button() }).tap();
	await other.getByRole('button', { name: m.lights_off_undo() }).tap();
	await expect(page.getByRole('button', { name: m.lights_off_button() })).toBeVisible();

	await page.getByRole('link', { name: m.live_page_leave() }).tap();
	await expect(page.getByRole('heading', { name: m.page_scenes(), level: 1 })).toBeVisible();
	await request.delete(`/api/v2/playlists/${playlist}`);
	for (const id of [dinner, dance]) await removeScene(request, id);
	await request.delete(`/api/v2/virtuals/${DESK}/effect`);
	await request.put(`/api/v2/virtuals/${SHELF}/effect`, { data: { type: 'rainbow' } });
});

test('play live: a press on a pad colors its lights, and another gives them back', async ({
	page,
	request
}) => {
	const scene = await addScene(request, 'Dinner', SHELF, 'gradient');
	const grid = { rows: 1, columns: 2, pads: [{ color: '#00ff00' }, { color: '#0000ff' }] };
	const made = await request.post('/api/v2/pad-sets', {
		data: { name: 'Bar', virtual_ids: [SHELF, DESK] }
	});
	const set = `/api/v2/pad-sets/${(await made.json()).id}`;
	await request.patch(set, { data: { grid } });
	const color = async () => (await read(request, `/api/v2/virtuals/${SHELF}`)).color_override;

	await page.goto('/#/live');
	const pads = page.getByRole('group', { name: 'Bar' });
	const blue = pads.getByRole('button', { name: m.shared_pad({ number: 2 }) });
	await pads.getByRole('button', { name: m.shared_pad({ number: 1 }) }).tap();
	await expect.poll(color).toBe('#00ff00');
	await blue.tap();
	await expect.poll(color).toBe('#0000ff');
	await expect(blue).toHaveAttribute('aria-pressed', 'true');
	await blue.tap();
	await expect.poll(color).toBe(null);
	await expect(blue).toHaveAttribute('aria-pressed', 'false');

	await request.delete(set);
	await removeScene(request, scene);
});

test.describe('with a mouse', () => {
	// On its phones, Playwright's Firefox gives a page no pointer events for a mouse.
	test.use({ hasTouch: false, isMobile: false });

	test('the lights flash for as long as the button is held', async ({ page, context, request }) => {
		await request.put(`/api/v2/virtuals/${SHELF}/effect`, { data: { type: 'rainbow' } });
		const lights = await context.newPage();
		await lights.goto(`/#/lights/${SHELF}`);
		const isWhite = () =>
			lights.getByTestId('preview').evaluate((canvas: HTMLCanvasElement) => {
				const { width } = canvas;
				const { data } = canvas.getContext('2d')!.getImageData(0, 0, width, 1);
				return data.length > 4 && data.every((part) => part === 255);
			});
		await expect.poll(isWhite).toBe(false);
		await page.goto('/#/live');
		const flash = page.getByRole('button', { name: m.flash_button() });
		await flash.hover();
		await page.mouse.down();
		await expect.poll(isWhite).toBe(true);
		await page.waitForTimeout(3000); // longer than it lasts by itself
		expect(await isWhite()).toBe(true);
		await page.mouse.up();
		await expect.poll(isWhite).toBe(false);

		// Also by keys. It ends when the page loses them.
		await flash.focus();
		await page.keyboard.down('Space');
		await expect.poll(isWhite).toBe(true);
		await page.getByRole('link', { name: m.live_page_leave() }).focus();
		await expect.poll(isWhite).toBe(false);
		await page.keyboard.up('Space');

		await page.getByRole('button', { name: m.lights_off_button() }).click();
		await expect(flash).toBeDisabled();
		await page.getByRole('button', { name: m.lights_off_undo() }).click();
		await expect(flash).toBeEnabled();
	});
});

test('without scenes it says what to do first', async ({ page }) => {
	await page.goto('/#/scenes');
	await expect(page.getByRole('link', { name: m.page_live() })).toBeHidden();
	await page.goto('/#/live');
	await expect(page.getByText(m.scenes_page_no_scenes())).toBeVisible();
});
