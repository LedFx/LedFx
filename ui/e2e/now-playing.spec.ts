import { expect, PANEL, SHELF, test, read } from './fixtures/ledfx';
import { play } from './fixtures/now-playing';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts } from './fixtures/names';

const COVER = 'linear-gradient(90deg, rgb(255, 0, 0) 0%, rgb(0, 0, 255) 100%)';

test('choose what the lights do with the track that plays', async ({ page, request }) => {
	const uses = async () => (await read(request, '/api/v2/now-playing')).config;
	await page.goto('/#/audio');
	await expect(page.getByRole('group', { name: m.page_now_playing() })).toContainText(
		m.track_nothing()
	);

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
	const players = page.getByRole('switch', { name: m.now_playing_players() });
	await expect(players).not.toBeChecked(); // it tells others what you hear, so only if you want it
	await players.click();
	const allowed = async () => (await read(request, '/api/v2/now-playing')).local_players;
	await expect.poll(allowed).toBe(true);
	await players.click();
	await expect.poll(allowed).toBe(false);
	await page.goto('/#/audio');
	await expect(page.getByRole('group', { name: m.page_now_playing() })).toHaveText(
		/Steady Beat\s*Test Bed · Generated/
	);
	await page.getByRole('link', { name: m.what_plays_on_lights() }).click();

	const colors = page.getByRole('region', { name: m.now_playing_colors_title() });
	await expect(colors.getByRole('switch')).toHaveAccessibleDescription(
		m.now_playing_colors_about()
	);
	await colors.getByRole('switch').click();
	await expect(colors.getByRole('checkbox', { name: 'Shelf strip' })).toBeChecked();
	await colors.getByRole('checkbox', { name: 'Shelf strip' }).click();
	await expect(colors.getByRole('checkbox', { name: 'Shelf strip' })).not.toBeChecked();
	await colors.getByRole('button', { name: m.picture_style_soft() }).click();
	await expect.poll(uses).toMatchObject({ gradient: { enabled: true, variant: 'led_safe' } });
	const { virtual_ids } = (await uses()).gradient;
	expect(virtual_ids).toHaveLength(3);
	expect(virtual_ids).not.toContain(SHELF);
	// Every light again, also one that is added later.
	await colors.getByRole('checkbox', { name: 'Shelf strip' }).click();
	await expect.poll(async () => (await uses()).gradient.virtual_ids).toBeNull();

	const cover = page.getByRole('region', { name: m.now_playing_cover_title(), exact: true });
	await cover.getByRole('switch').click();
	await expect(cover).toContainText(m.now_playing_use_choose());
	await expect(cover.getByRole('checkbox', { name: 'Shelf strip' })).toBeHidden(); // one row
	await cover.getByRole('checkbox').first().click();
	await expect(cover).not.toContainText(m.now_playing_use_choose());
	await cover.getByRole('spinbutton', { name: m.now_playing_use_seconds() }).fill('5');
	await cover.getByRole('spinbutton', { name: m.now_playing_use_seconds() }).press('Enter');
	await expect
		.poll(async () => (await uses()).album_art)
		.toEqual({ enabled: true, duration_s: 5, virtual_ids: [PANEL] });

	const title = page.getByRole('region', { name: m.now_playing_track_title() });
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

test('one effect can keep its gradient, or always take the colors of the cover', async ({
	page,
	request
}) => {
	const effect = `/api/v2/virtuals/${SHELF}/effect`;
	const before = await (await request.get(effect)).json();
	await request.put(effect, { data: { type: 'gradient' } });
	await page.goto(`/#/lights/${SHELF}`);
	await page.getByRole('button', { name: m.schema_form_advanced() }).click();
	await page.locator('[data-field="gradient_source"]').getByRole('combobox').click();
	await page.getByRole('option', { name: ledfxTexts.schemas_gradient_source_choice_album }).click();
	await expect.poll(async () => (await read(request, effect)).config.gradient_source).toBe('album');
	await request.put(effect, { data: { type: before.type, config: before.config } });
});

test('a light that shows the cover says so, and shows it in its settings', async ({
	page,
	request
}) => {
	const src = 'now_playing/now_playing.jpg';
	const artwork = { src, hash: 'a1', gradients: {} };
	await play(page, () => ({ track: {}, artwork }));
	const image = await (
		await request.get('/api/v2/images/thumbnail?src=builtin://flame.webp')
	).body();
	await page.route(/thumbnail\?.*now_playing/, (route) =>
		route.fulfill({ body: image, contentType: 'image/webp' })
	);
	// LedFx gives the effect the file itself, which it shows nobody.
	const effect = `/api/v2/virtuals/${PANEL}/effect`;
	const before = await read(request, effect);
	await request.put(effect, { data: { type: 'imagespin' } });
	await page.route('**/api/v2/virtuals', async (route) => {
		const answer = await route.fetch();
		const lights = await answer.json();
		const { config } = lights.find(({ id }: { id: string }) => id === PANEL).effect;
		config.image_source = `/config/assets/${src}`;
		await route.fulfill({ json: lights });
	});
	await page.goto(`/#/lights/${PANEL}`);
	const picture = page.locator('[data-field="image_source"] button[aria-labelledby]');
	await expect(picture).toHaveText(m.picture_control_cover());
	await expect
		.poll(() => picture.locator('img').evaluate((img: HTMLImageElement) => img.naturalWidth))
		.toBeGreaterThan(0);
	await page.unrouteAll({ behavior: 'ignoreErrors' });
	await request.put(effect, { data: { type: before.type, config: before.config } });
});

test('says where in the track the player is, without asking again', async ({ page, request }) => {
	let track: object = { position_ms: 65_000, duration_ms: 225_000, is_playing: true };
	let asked = 0;
	await play(page, () => {
		asked++;
		return { track };
	});
	const plays = page.getByRole('group', { name: m.page_now_playing() });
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
	await expect(plays).toContainText(m.play_time_paused_at({ time: '1:10 / 3:45' }));
	track = { is_playing: true };
	await change(false);
	await expect(plays).toHaveText(/Test Bed · Generated\s*$/);
});

test('on a Mac, the switch for players is there with Spotify, for its covers', async ({
	page,
	request
}) => {
	await page.route('**/api/v2/system', async (route) => {
		const json = await (await route.fetch()).json();
		await route.fulfill({
			json: { ...json, features: { ...json.features, local_players: false } }
		});
	});
	await page.goto('/#/now-playing');
	const players = page.getByRole('switch', { name: m.now_playing_players() });
	await expect(page.getByRole('region', { name: m.now_playing_colors_title() })).toBeVisible();
	await expect(players).toBeHidden();
	const answer = await request.post('/api/v2/integrations', {
		data: { type: 'spotify', config: {} }
	});
	await expect(players).toBeVisible();
	await request.delete(`/api/v2/integrations/${(await answer.json()).id}`);
	await expect(players).toBeHidden();
});

test('a player that can be told what to do has buttons, and a Spotify song a link', async ({
	page,
	request
}) => {
	const url = 'https://open.spotify.com/track/2JRo0gjbX4GrCqBYdRohoo';
	let is_playing = true;
	let hasNext = true;
	await play(page, () => ({
		track: { song_id: '2JRo0gjbX4GrCqBYdRohoo', url, is_playing },
		actions: [is_playing ? 'pause' : 'play', ...(hasNext ? ['next'] : [])]
	}));
	const asked: string[] = [];
	await page.route('**/api/v2/now-playing/*', async (route) => {
		const action = route.request().url().split('/').at(-1)!;
		asked.push(action);
		if (action === 'next') {
			const error = {
				type: 'about:blank',
				title: 'Conflict',
				status: 409,
				detail: 'No next song.'
			};
			return route.fulfill({ status: 409, json: error, contentType: 'application/problem+json' });
		}
		is_playing = action === 'play';
		await route.fulfill({ status: 204 });
	});
	await page.goto('/#/now-playing');
	const plays = page.getByRole('group', { name: m.page_now_playing() });
	await expect(plays.getByRole('link', { name: m.spotify_link_open() })).toHaveAttribute(
		'href',
		url
	);
	await expect(plays.getByRole('button', { name: m.track_previous() })).toBeHidden();
	await plays.getByRole('button', { name: m.track_pause() }).click();
	const again = plays.getByRole('button', { name: m.track_play() });
	await expect(again).toBeFocused();
	await page.keyboard.press('Enter');
	await expect(plays.getByRole('button', { name: m.track_pause() })).toBeFocused();
	await plays.getByRole('button', { name: m.track_next() }).click();
	await expect(page.getByText('No next song.')).toBeVisible();
	expect(asked).toEqual(['pause', 'play', 'next']);

	// The last song: what had the focus is gone.
	hasNext = false;
	await expect(plays.getByRole('button', { name: m.track_next() })).toBeFocused();
	await request.patch('/api/v2/now-playing', {
		data: { config: { album_art: { enabled: true } } }
	});
	await expect(plays.getByRole('button', { name: m.track_next() })).toBeHidden();
	await expect(plays.getByRole('button', { name: m.track_pause() })).toBeFocused();

	await page.unroute('**/api/v2/now-playing');
	await play(page, () => ({ actions: [] }));
	await request.patch('/api/v2/now-playing', {
		data: { config: { album_art: { enabled: false } } }
	});
	await page.reload();
	await expect(plays).toContainText('Steady Beat');
	await expect(plays.getByRole('button')).toHaveCount(0);
	await expect(plays.getByRole('link')).toHaveCount(0);
});
