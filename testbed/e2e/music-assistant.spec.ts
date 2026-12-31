import { MusicAssistant } from '../setup/music-assistant.ts';
import { PORTS } from '../testbed.ts';
import { COLOR, expect, type LedFx, test } from './fixtures.ts';
import { say } from './texts.ts';

/** Speakers of Music Assistant's own, for trying things out. LedFx is none of them. */
const [KITCHEN, BEDROOM] = ['Demo Open Speaker', 'Demo Guest Speaker'];
const music = new MusicAssistant(`http://localhost:${PORTS['Music Assistant']}`);
test.beforeAll(() => music.logIn());
test.afterEach(async () => {
	const { player_id: queue_id } = await music.player(KITCHEN);
	await music.do('player_queues/stop', { queue_id });
});

async function connect(ledfx: LedFx) {
	const token = await music.makeToken('LedFx');
	const config = { name: 'Rooms', ip_address: 'music-assistant', token };
	await ledfx.call('POST', '/api/v2/integrations', {
		type: 'music_assistant',
		config,
		active: true
	});
}

test('LedFx knows the song on another speaker of Music Assistant, and pauses it', async ({
	page,
	ledfx
}) => {
	expect(await ledfx.call('GET', '/api/v2/integrations')).toEqual([]);
	await page.goto('/#/add-integration/music_assistant');
	await page.getByRole('button', { name: say('action_search') }).click();
	await page
		.getByRole('button', { name: `${say('address_search_use')} Music Assistant` })
		.click({ timeout: 15_000 });
	const form = page.getByRole('form', { name: say('shared_integration_settings') });
	const token = form.locator('[data-field="token"] input');
	await token.fill('not a token');
	await form.getByRole('button', { name: say('action_add'), exact: true }).click();
	const trouble = async () => (await ledfx.call('GET', '/api/v2/integrations'))[0]?.trouble?.code;
	await expect.poll(trouble).toBe('wrong_login');
	await token.fill(await music.makeToken('LedFx'));
	await form.getByRole('button', { name: say('action_save') }).click();
	await expect(page.getByText(say('integration_status_connected'), { exact: true })).toBeVisible({
		timeout: 15_000
	});

	const choice = page.getByRole('region', { name: say('integration_guides_music_assistant_use') });
	await expect(choice.getByRole('radio', { name: say('speaker_choice_any') })).toBeChecked();
	await music.playOn(KITCHEN);
	const plays = choice.getByRole('group', { name: say('page_now_playing') });
	await expect(plays).toContainText('Steady Beat', { timeout: 15_000 });
	await expect(plays).toContainText('Test Bed');
	const cover = plays.locator('img');
	await expect.poll(() => cover.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(256);
	await expect(choice.getByRole('listitem').filter({ hasText: KITCHEN })).toContainText(
		say('speaker_choice_plays')
	);

	// Only the speaker that is chosen counts.
	await choice.getByRole('radio', { name: BEDROOM }).check();
	await expect(plays).toBeHidden();
	await choice.getByRole('radio', { name: KITCHEN }).check();
	await expect(plays).toContainText('Steady Beat');

	const state = async () => (await music.player(KITCHEN)).playback_state;
	await plays.getByRole('button', { name: say('track_pause') }).click();
	await expect.poll(state).toBe('paused');
	await plays.getByRole('button', { name: say('track_play') }).click();
	await expect.poll(state).toBe('playing');
});

/** Which of its three lamps a pixel shows most of. */
function strongest(color: string): string {
	const [red = 0, green = 0, blue = 0] = [1, 3, 5].map((at) =>
		parseInt(color.slice(at, at + 2), 16)
	);
	const most = Math.max(red, green, blue);
	if (most === 0) return 'dark';
	return most === green ? 'green' : most === red ? 'red' : 'blue';
}

test('the lights take the colors of the cover that shows when that is switched on', async ({
	page,
	ledfx,
	wall
}) => {
	const GREEN = '#00ff00';
	const shelf = await ledfx.addShelf();
	const gradient = `linear-gradient(90deg, ${GREEN} 0%, ${GREEN} 100%)`;
	await ledfx.setEffect(shelf, 'gradient', { ...COLOR, gradient });
	await connect(ledfx);
	await page.goto('/#/now-playing');
	await music.playOn(KITCHEN);
	const plays = page.getByRole('group', { name: say('page_now_playing') });
	await expect(plays.locator('img')).toBeVisible({ timeout: 15_000 });
	await wall.becomes('ddp', 50, GREEN);
	const colors = page
		.getByRole('region', { name: say('now_playing_colors_title') })
		.getByRole('switch');
	try {
		await colors.click();
		// The cover is red on the left and blue on the right.
		await expect
			.poll(async () => [...new Set((await wall.pixels('ddp')).map(strongest))].toSorted())
			.toEqual(['blue', 'red']);
	} finally {
		const config = { gradient: { enabled: false } };
		await ledfx.call('PATCH', '/api/v2/now-playing', { config });
	}
});

test('a scene starts at the moment that was chosen in a song, the next time it plays', async ({
	page,
	ledfx,
	wall
}) => {
	const [RED, BLUE] = ['#ff0000', '#0000ff'];
	const shelf = await ledfx.addShelf();
	await ledfx.setEffect(shelf, 'single_color', { ...COLOR, color: RED });
	await ledfx.addScene('Drop', shelf, BLUE);
	await connect(ledfx);

	await page.goto('/#/now-playing');
	await music.playOn(KITCHEN);
	const moments = page.getByRole('region', { name: say('song_moments_list') });
	// It is with the song, and beside the button.
	await expect(page.getByText(/^0:0[5-9] \/ 2:40$/).first()).toBeVisible({ timeout: 30_000 });
	await moments.getByRole('button', { name: say('song_moments_add') }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('combobox', { name: say('song_moments_scene') }).click();
	await page.getByRole('option', { name: 'Drop' }).click();
	await expect(page.getByText(/^0:1\d \/ 2:40$/).first()).toBeVisible({ timeout: 10_000 }); // it plays on
	await dialog.getByRole('button', { name: say('action_save') }).click();
	await expect(moments).toContainText('Drop');
	const [{ position_ms: moment, ...song }] = await ledfx.call('GET', '/api/v2/song-moments');
	expect(song).toMatchObject({ title: 'Steady Beat', artist: 'Test Bed', song_id: null });

	// Not now: the moment has passed.
	await wall.becomes('ddp', 50, RED);
	const position = async (): Promise<number> =>
		(await ledfx.call('GET', '/api/v2/now-playing')).track?.position_ms ?? 0;
	await music.playOn(KITCHEN);
	await expect.poll(position).toBeLessThan(moment - 1000);
	await wall.becomes('ddp', 50, RED);
	await expect
		.poll(async () => (await wall.pixels('ddp'))[0], { timeout: 20_000, intervals: [50] })
		.toBe(BLUE);
	const late = (await position()) - moment;
	expect(late).toBeGreaterThan(-100);
	expect(late).toBeLessThan(1000);
});
