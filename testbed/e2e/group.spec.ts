// LedFx in a group of Music Assistant's, which a speaker leads.
import type { Page } from '@playwright/test';
import { MusicAssistant } from '../setup/music-assistant.ts';
import { PORTS } from '../testbed.ts';
import { expect, type LedFx, test as base } from './fixtures.ts';
import { say } from './texts.ts';

const SPEAKER = 'Radio'; // sendspin/speaker.py

const test = base.extend<{ music: MusicAssistant }>({
	music: async ({ ledfx }, use) => {
		const music = new MusicAssistant(`http://localhost:${PORTS['Music Assistant']}`);
		await music.logIn();
		await listenToMusicAssistant(ledfx);
		const { player_id: target_player } = await music.player(SPEAKER);
		await expect(() => music.player('LedFx')).toPass();
		const { player_id } = await music.player('LedFx');
		await music.do('players/cmd/volume_set', { player_id: target_player, volume_level: 22 });
		await music.do('players/cmd/volume_mute', { player_id: target_player, muted: false });
		// Music Assistant doesn't do it yet in the first moment after LedFx has connected.
		await expect(async () => {
			await music.do('players/cmd/set_members', { target_player, player_ids_to_add: [player_id] });
			expect(await members(music)).toEqual([target_player, player_id]);
		}).toPass();
		await use(music);
		await music.do('players/cmd/stop', { player_id: target_player });
		await music.do('players/cmd/ungroup', { player_id });
	}
});

async function listenToMusicAssistant(ledfx: LedFx) {
	const NAME = 'Music Assistant';
	await ledfx.addSendspin(NAME, 'ws://music-assistant:8927/sendspin');
	const { items } = await ledfx.call('GET', '/api/v2/audio/devices');
	const { id } = items.find(({ name }: { name: string }) => name === NAME);
	await ledfx.call('PATCH', '/api/v2/config', { audio: { audio_device_id: id } });
	await ledfx.setEffect(await ledfx.addShelf(), 'energy', {});
}

/** Once it hears something. */
async function whatLedFxHears(page: Page) {
	await page.goto('/#/audio');
	const hears = page.getByRole('region', { name: say('audio_hears') }).getByRole('status');
	await expect(hears).toContainText(say('spectrum_sound'), { timeout: 15_000 });
	return hears;
}

const members = async (music: MusicAssistant) => (await music.player(SPEAKER)).group_members;

test('the volume and mute of a group are those of its speaker, and LedFx goes on with the music', async ({
	page,
	ledfx,
	music
}) => {
	expect((await music.player('LedFx')).volume_control).toBe('none');
	const { player_id, group_volume } = await music.player(SPEAKER);
	expect(group_volume).toBe(22);
	await music.playOn(SPEAKER);
	const hears = await whatLedFxHears(page);
	const volumeAndMute = async () => {
		const { volume_level, volume_muted } = await music.player(SPEAKER);
		return [volume_level, volume_muted];
	};
	await music.do('players/cmd/group_volume', { player_id, volume_level: 30 });
	await expect.poll(volumeAndMute).toEqual([30, false]);
	for (const muted of [true, false]) {
		await music.do('players/cmd/group_volume_mute', { player_id, muted });
		await expect.poll(volumeAndMute).toEqual([30, muted]);
		await page.waitForTimeout(3000); // time enough for LedFx to take it for silence
		await expect(hears).toContainText(say('spectrum_sound'));
		const { silence_scene } = await ledfx.call('GET', '/api/v2/system');
		expect(silence_scene).toMatchObject({ audio_silent: false });
	}
});

test('LedFx is still in its group after a restart, and hears what the group plays', async ({
	page,
	ledfx,
	music
}) => {
	const before = await members(music);
	await ledfx.restartBy(() => ledfx.call('POST', '/api/v2/system/restart', {}));
	await expect.poll(() => members(music), { timeout: 20_000 }).toEqual(before);
	await music.playOn(SPEAKER);
	await whatLedFxHears(page);
});
