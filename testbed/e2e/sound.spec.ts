import type { Page } from '@playwright/test';
import { MusicAssistant } from '../setup/music-assistant.ts';
import { PORTS } from '../testbed.ts';
import { expect, inside, type LedFx, test } from './fixtures.ts';
import { pulseOf } from './frames.ts';

/** LedFx only listens while an effect wants sound. */
async function wantSound(ledfx: LedFx) {
	const light = await ledfx.addShelf();
	await ledfx.setEffect(light, 'energy', {});
}

async function listenTo(page: Page, input: string | RegExp) {
	await page.goto('/#/audio');
	await page.getByRole('radio', { name: input }).check();
	await expect(page.getByRole('radio', { name: input })).toBeChecked();
	return page.getByRole('region', { name: 'What LedFx hears' }).getByRole('status');
}

test('LedFx hears what this computer plays', async ({ page, ledfx, wall }) => {
	await wantSound(ledfx);
	const status = await listenTo(page, 'pulse');
	await expect(status).toContainText('silence');
	const play = 'PULSE_SERVER=unix:/home/ledfx/pulse/native paplay /music/steady-beat.flac';
	inside('ledfx', ['setpriv', '--reuid', 'ledfx', 'sh', '-c', `${play} >/dev/null 2>&1 &`]);
	try {
		await expect(status).toContainText('hears sound');
		await expect
			.poll(async () => (await wall.pixels('ddp')).some((colour) => colour !== '#000000'))
			.toBe(true);
		// Loud for 8 seconds, with 120 beats a minute.
		const beat = pulseOf(await wall.record('ddp', 4), 300, 800);
		expect(Math.abs(beat - 500)).toBeLessThanOrEqual(20);
	} finally {
		inside('ledfx', ['sh', '-c', 'pkill paplay || true']);
	}
	await expect(status).toContainText('silence');
});

test('LedFx finds a Sendspin server, by the name it gives itself, and hears it', async ({
	page,
	ledfx
}) => {
	await wantSound(ledfx);
	await page.goto('/#/add-sound-server');
	await page.getByRole('button', { name: 'Search' }).click();
	await page.getByRole('button', { name: 'Add and listen Test bed' }).click({ timeout: 15_000 });
	const status = await listenTo(page, 'test-bed');
	await expect(status).toContainText('hears sound', { timeout: 15_000 });
});

test('LedFx hears what a Snapserver plays', async ({ page, ledfx }) => {
	await wantSound(ledfx);
	await page.goto('/#/add-sound-server/snapcast');
	await page.getByRole('textbox', { name: 'Name', exact: true }).fill('Living room');
	await page.getByRole('textbox', { name: 'Address' }).fill('snapcast');
	await page.getByRole('button', { name: 'Add and listen' }).click();
	const status = await listenTo(page, 'living-room');
	await expect(status).toContainText('hears sound', { timeout: 15_000 });
});

test('LedFx is a player of Music Assistant', async ({ page, ledfx }) => {
	const music = new MusicAssistant(`http://localhost:${PORTS['Music Assistant']}`);
	await music.logIn();
	await wantSound(ledfx);
	await ledfx.addSendspin('Music Assistant', 'ws://music-assistant:8927/sendspin');
	const status = await listenTo(page, /music.assistant/i);
	const player = async () =>
		(await music.do<{ player_id: string; name: string; available: boolean }[]>('players/all')).find(
			({ name, available }) => available && name === 'LedFx'
		);
	await expect.poll(async () => (await player())?.name).toBe('LedFx');
	const queue_id = (await player())!.player_id;

	const [track] = await music.do<{ uri: string; name: string }[]>('music/tracks/library_items');
	expect(track?.name).toBe('Steady Beat');
	await music.do('player_queues/play_media', { queue_id, media: [track!.uri], option: 'replace' });
	await expect(status).toContainText('hears sound', { timeout: 15_000 });
	const plays = page.getByRole('group', { name: 'What plays' });
	await expect(plays).toContainText('Steady Beat');
	await expect(plays).toContainText('Test Bed');
	const cover = plays.locator('img');
	await expect.poll(() => cover.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(256);

	await music.do('player_queues/pause', { queue_id });
	await expect(status).toContainText('silence', { timeout: 15_000 });
});
