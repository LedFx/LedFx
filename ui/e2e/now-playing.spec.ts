import { expect, PANEL, SHELF, test, read } from './fixtures/ledfx';

const COVER = 'linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(0, 0, 255) 100%)';

test('choose what the lights do with the track that plays', async ({ page, request }) => {
	const uses = async () => (await read(request, '/api/v2/now-playing')).config;
	await page.goto('/#/audio');
	await expect(page.getByRole('group', { name: 'What plays' })).toContainText('Nothing that LedFx');

	// No player here, so the track is made up. The test bed has a real one.
	await page.route('**/api/v2/now-playing', async (route) => {
		if (route.request().method() !== 'GET') return route.fallback();
		// A page that moves on meanwhile no longer wants the answer.
		const response = await route.fetch().catch(() => undefined);
		if (!response) return;
		const track = { title: 'Steady Beat', artist: 'Test Bed', album: 'Generated', track_id: null };
		const gradients = { led_safe: COVER, led_punchy: COVER, led_max: COVER };
		const picture = { content_type: null, width: null, height: null, hash: 'a1' };
		const artwork = { ...picture, src: 'cover.jpg', gradients };
		const json = await response.json().catch(() => undefined);
		if (json) await route.fulfill({ json: { ...json, track, artwork } }).catch(() => {});
	});
	await page.goto('/#/now-playing');
	await page.reload();
	const players = page.getByRole('switch', { name: 'Players on LedFx’s computer' });
	await expect(players).not.toBeChecked(); // it tells others what you hear, so only if you want it
	await players.click();
	const allowed = async () => (await read(request, '/api/v2/now-playing')).local_players;
	await expect.poll(allowed).toBe(true);
	await players.click();
	await expect.poll(allowed).toBe(false);
	await page.goto('/#/audio');
	await expect(page.getByRole('group', { name: 'What plays' })).toHaveText(
		/Steady Beat\s*Test Bed · Generated/
	);
	await page.getByRole('link', { name: 'Show it on your lights' }).click();

	const colours = page.getByRole('region', { name: 'Colours from the cover' });
	await colours.getByRole('switch').click();
	await expect(colours.getByRole('checkbox', { name: 'Shelf strip' })).toBeChecked();
	await colours.getByRole('checkbox', { name: 'Shelf strip' }).click();
	await expect(colours.getByRole('checkbox', { name: 'Shelf strip' })).not.toBeChecked();
	await colours.getByRole('radio', { name: 'Soft' }).check();
	await expect.poll(uses).toMatchObject({ gradient: { enabled: true, variant: 'led_safe' } });
	const { virtual_ids } = (await uses()).gradient;
	expect(virtual_ids).toHaveLength(3);
	expect(virtual_ids).not.toContain(SHELF);
	// Every light again, also one that is added later.
	await colours.getByRole('checkbox', { name: 'Shelf strip' }).click();
	await expect.poll(async () => (await uses()).gradient.virtual_ids).toBeNull();

	const cover = page.getByRole('region', { name: 'The cover', exact: true });
	await cover.getByRole('switch').click();
	await expect(cover).toContainText('Until then it shows nowhere');
	await expect(cover.getByRole('checkbox', { name: 'Shelf strip' })).toBeHidden(); // one row
	await cover.getByRole('checkbox').first().click();
	await expect(cover).not.toContainText('Until then it shows nowhere');
	await cover.getByRole('spinbutton', { name: 'Seconds' }).fill('5');
	await cover.getByRole('spinbutton', { name: 'Seconds' }).press('Enter');
	await expect
		.poll(async () => (await uses()).album_art)
		.toEqual({ enabled: true, duration_s: 5, virtual_ids: [PANEL] });

	const title = page.getByRole('region', { name: 'Artist and title' });
	await title.getByRole('switch').click();
	await expect(title.getByRole('group').or(title.getByRole('checkbox')).first()).toBeVisible();
	await expect(title.getByRole('combobox')).toBeHidden(); // LedFx has no presets for it
	const presets = '/api/v2/effects/texter2d/presets';
	const mine = await request.post(presets, { data: { name: 'Big letters', config: {} } });
	const { id } = await mine.json();
	await title.getByRole('combobox').click();
	await page.getByRole('option', { name: 'Big letters' }).click();
	await expect.poll(async () => (await uses()).track_text.preset_id).toBe(id);
	await request.delete(`${presets}/${id}`);
	const config = {
		gradient: { enabled: false, virtual_ids: null },
		album_art: { enabled: false, virtual_ids: [] },
		track_text: { enabled: false, virtual_ids: [], preset_id: null }
	};
	expect((await request.patch('/api/v2/now-playing', { data: { config } })).ok()).toBe(true);
});

test('one effect can keep its gradient, or always take the colours of the cover', async ({
	page,
	request
}) => {
	const effect = `/api/v2/virtuals/${SHELF}/effect`;
	const before = await (await request.get(effect)).json();
	await request.put(effect, { data: { type: 'gradient' } });
	await page.goto(`/#/lights/${SHELF}`);
	await page.getByRole('button', { name: 'Advanced' }).click();
	await page.getByRole('combobox', { name: 'When a track with a cover plays' }).click();
	await page.getByRole('option', { name: 'Take the colours of the cover' }).click();
	await expect.poll(async () => (await read(request, effect)).config.gradient_source).toBe('album');
	await request.put(effect, { data: { type: before.type, config: before.config } });
});
