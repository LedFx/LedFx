import type { Page } from '@playwright/test';
import { MusicAssistant } from '../setup/music-assistant.ts';
import { PORTS } from '../testbed.ts';
import { expect, inside, type LedFx, logged, test } from './fixtures.ts';
import { pulseOf } from './frames.ts';
import { say } from './texts.ts';

/** LedFx only listens while an effect wants sound. */
async function wantSound(ledfx: LedFx) {
	const light = await ledfx.addShelf();
	await ledfx.setEffect(light, 'energy', {});
}

async function listenTo(page: Page, input: string | RegExp) {
	await page.goto('/#/audio');
	await page.getByRole('radio', { name: input }).check();
	await expect(page.getByRole('radio', { name: input })).toBeChecked();
	return page.getByRole('region', { name: say('audio_hears') }).getByRole('status');
}

test('LedFx hears what this computer plays', async ({ page, ledfx, wall }) => {
	await wantSound(ledfx);
	const status = await listenTo(page, 'pulse');
	await expect(status).toContainText(say('spectrum_silence'));
	const play = 'PULSE_SERVER=unix:/home/ledfx/pulse/native paplay /music/steady-beat.flac';
	inside('ledfx', ['setpriv', '--reuid', 'ledfx', 'sh', '-c', `${play} >/dev/null 2>&1 &`]);
	try {
		await expect(status).toContainText(say('spectrum_sound'));
		await expect
			.poll(async () => (await wall.pixels('ddp')).some((color) => color !== '#000000'))
			.toBe(true);
		// Loud for 8 seconds, with 120 beats a minute.
		const beat = pulseOf(await wall.record('ddp', 4), 300, 800);
		expect(Math.abs(beat - 500)).toBeLessThanOrEqual(20);
	} finally {
		inside('ledfx', ['sh', '-c', 'pkill paplay || [ $? = 1 ]']);
	}
	await expect(status).toContainText(say('spectrum_silence'));
});

test('LedFx finds a Sendspin server, by the name it gives itself, and hears it', async ({
	page,
	ledfx
}) => {
	await wantSound(ledfx);
	await page.goto('/#/add-sound-server');
	await page.getByRole('button', { name: say('action_search') }).click();
	await page
		.getByRole('button', { name: `${say('action_add')} Test bed` })
		.click({ timeout: 15_000 });
	const status = await listenTo(page, 'Test bed');
	await expect(status).toContainText(say('spectrum_sound'), { timeout: 15_000 });
});

test('the server that plays is chosen and plays on when the one before it is removed', async ({
	page,
	ledfx
}) => {
	await wantSound(ledfx);
	const first = await ledfx.addSendspin('First', 'ws://music-assistant:8927/sendspin');
	await ledfx.addSendspin('Second', 'ws://sendspin:8927/sendspin');
	const connects = 'Connecting to Sendspin server';
	const before = new Date();
	const status = await listenTo(page, 'Second');
	await expect(status).toContainText(say('spectrum_sound'), { timeout: 15_000 });
	expect(logged('ledfx', before)).toContain(connects);

	const start = new Date();
	await ledfx.call('DELETE', `/api/v2/sendspin-servers/${first.id}`);
	await expect(page.getByRole('radio', { name: 'First' })).toBeHidden();
	await expect(page.getByRole('radio', { name: 'Second' })).toBeChecked();
	// What the page of LedFx 2 and Home Assistant go by: a number, which is another one now.
	const { active_device_index, devices } = await ledfx.call('GET', '/api/audio/devices');
	expect(devices[active_device_index]).toMatch(/second$/i);
	await page.waitForTimeout(3000);
	await expect(status).toContainText(say('spectrum_sound'));
	expect(logged('ledfx', start)).not.toContain(connects);
});

test('LedFx hears what a Snapserver plays', async ({ page, ledfx }) => {
	await wantSound(ledfx);
	await page.goto('/#/add-sound-server/snapcast');
	await page.locator('[data-field="name"]').getByRole('textbox').fill('Living room');
	await page.locator('[data-field="host"]').getByRole('textbox').fill('snapcast');
	await page.getByRole('button', { name: say('action_add'), exact: true }).click();
	const status = await listenTo(page, 'Living room');
	await expect(status).toContainText(say('spectrum_sound'), { timeout: 15_000 });
});

test('LedFx is a player of Music Assistant', async ({ page, ledfx }) => {
	const music = new MusicAssistant(`http://localhost:${PORTS['Music Assistant']}`);
	await music.logIn();
	await wantSound(ledfx);
	await ledfx.addSendspin('Music Assistant', 'ws://music-assistant:8927/sendspin');
	const status = await listenTo(page, /music.assistant/i);
	await expect(() => music.player('LedFx')).toPass();
	const { player_id: queue_id } = await music.player('LedFx');

	const [track] = await music.do<{ uri: string; name: string }[]>('music/tracks/library_items');
	expect(track?.name).toBe('Steady Beat');
	await music.do('player_queues/play_media', { queue_id, media: [track!.uri], option: 'replace' });
	await expect(status).toContainText(say('spectrum_sound'), { timeout: 15_000 });
	const plays = page.getByRole('group', { name: say('page_now_playing') });
	await expect(plays).toContainText('Steady Beat');
	await expect(plays).toContainText('Test Bed');
	const cover = plays.locator('img');
	await expect.poll(() => cover.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(256);

	await music.do('player_queues/pause', { queue_id });
	await expect(status).toContainText(say('spectrum_silence'), { timeout: 15_000 });
});
