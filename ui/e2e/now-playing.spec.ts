import type { Page } from '@playwright/test';
import { expect, PANEL, SHELF, test, read } from './fixtures/ledfx';

const COVER = 'linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(0, 0, 255) 100%)';

const TRACK = {
	title: 'Steady Beat',
	artist: 'Test Bed',
	album: 'Generated',
	track_id: null,
	song_id: null,
	url: null,
	position_ms: null,
	duration_ms: null,
	is_playing: null
};

/** Makes up a track, as no player is here. The test bed has a real one. */
async function play(page: Page, answer: () => { track?: object; artwork?: object }) {
	await page.route('**/api/v2/now-playing', async (route) => {
		if (route.request().method() !== 'GET') return route.fallback();
		// A page that moves on meanwhile no longer wants the answer.
		const response = await route.fetch().catch(() => undefined);
		const json = await response?.json().catch(() => undefined);
		if (!json) return;
		const { track, artwork } = answer();
		const made = { ...json, track: { ...TRACK, ...track }, ...(artwork && { artwork }) };
		await route.fulfill({ json: made }).catch(() => {});
	});
}

test('choose what the lights do with the track that plays', async ({ page, request }) => {
	const uses = async () => (await read(request, '/api/v2/now-playing')).config;
	await page.goto('/#/audio');
	await expect(page.getByRole('group', { name: 'What plays' })).toContainText('Nothing that LedFx');

	const artwork = {
		src: 'cover.jpg',
		content_type: null,
		width: null,
		height: null,
		hash: 'a1',
		gradients: { led_safe: COVER, led_punchy: COVER, led_max: COVER }
	};
	await play(page, () => ({ artwork }));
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

test('says where in the track the player is, without asking again', async ({ page, request }) => {
	let track: object = { position_ms: 65_000, duration_ms: 225_000, is_playing: true };
	let asked = 0;
	await play(page, () => {
		asked++;
		return { track };
	});
	const plays = page.getByRole('group', { name: 'What plays' });
	await page.goto('/#/audio');
	await expect(plays).toContainText('1:07 / 3:45');
	const before = asked;
	await expect(plays).toContainText('1:09 / 3:45');
	expect(asked).toBe(before);

	// Any change of it makes the page ask.
	const change = (enabled: boolean) =>
		request.patch('/api/v2/now-playing', { data: { config: { album_art: { enabled } } } });
	track = { position_ms: 70_000, duration_ms: 225_000, is_playing: false };
	await change(true);
	await expect(plays).toContainText('Paused at 1:10 / 3:45');
	track = { is_playing: true };
	await change(false);
	await expect(plays).toHaveText(/Test Bed · Generated\s*$/);
});
