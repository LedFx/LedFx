import { MusicAssistant } from '../setup/music-assistant.ts';
import { PORTS } from '../testbed.ts';
import { expect, test } from './fixtures.ts';

/** Speakers of Music Assistant's own, for trying things out. LedFx is none of them. */
const [KITCHEN, BEDROOM] = ['Demo Open Speaker', 'Demo Guest Speaker'];
const music = new MusicAssistant(`http://localhost:${PORTS['Music Assistant']}`);
test.beforeAll(() => music.logIn());
test.afterEach(async () => {
	const { player_id: queue_id } = await music.player(KITCHEN);
	await music.do('player_queues/stop', { queue_id });
});

test('LedFx knows the song on another speaker of Music Assistant, and pauses it', async ({
	page,
	ledfx
}) => {
	expect(await ledfx.call('GET', '/api/v2/integrations')).toEqual([]);
	await page.goto('/#/add-integration/music_assistant');
	await page.getByRole('button', { name: 'Search' }).click();
	await page.getByRole('button', { name: /^Use Music Assistant/ }).click({ timeout: 15_000 });
	const form = page.getByRole('form', { name: 'Integration settings' });
	const token = form.getByLabel(/^Access token/).first();
	await token.fill('not a token');
	await form.getByRole('button', { name: 'Add', exact: true }).click();
	await expect(page.getByText("doesn't accept the access token")).toBeVisible({ timeout: 15_000 });
	await token.fill(await music.makeToken('LedFx'));
	await form.getByRole('button', { name: 'Save' }).click();
	await expect(page.getByText('Connected', { exact: true })).toBeVisible({ timeout: 15_000 });

	const choice = page.getByRole('region', { name: 'Whose song counts' });
	await expect(choice.getByRole('radio', { name: 'Whichever plays' })).toBeChecked();
	await music.playOn(KITCHEN);
	const plays = choice.getByRole('group', { name: 'What plays' });
	await expect(plays).toContainText('Steady Beat', { timeout: 15_000 });
	await expect(plays).toContainText('Test Bed');
	const cover = plays.locator('img');
	await expect.poll(() => cover.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(256);
	await expect(choice.getByRole('listitem').filter({ hasText: KITCHEN })).toContainText('Playing');

	// Only the speaker that is chosen counts.
	await choice.getByRole('radio', { name: BEDROOM }).check();
	await expect(plays).toBeHidden();
	await choice.getByRole('radio', { name: KITCHEN }).check();
	await expect(plays).toContainText('Steady Beat');

	const state = async () => (await music.player(KITCHEN)).playback_state;
	await plays.getByRole('button', { name: 'Pause the song' }).click();
	await expect.poll(state).toBe('paused');
	await plays.getByRole('button', { name: 'Play the song' }).click();
	await expect.poll(state).toBe('playing');
});
