// Not a test: "npm run screenshots" writes docs/screenshots/ with it.
import type { Page } from '@playwright/test';
import { BUTTON, FLASH, SLIDER, startQlc } from '../scripts/services.ts';
import { chooseInput, playBeat } from '../scripts/sound.ts';
import { DESK, expect, PANEL, ROOM, SHELF, test, choose } from './fixtures/ledfx';
import { NO_VERSION } from './fixtures/pictures';
import { m } from '../src/lib/paraglide/messages.js';

test.skip(!process.env.SCREENSHOTS, 'only with SCREENSHOTS=1');

/** What the page shows now. */
const snap = async (page: Page, name: string, wait = 500) => {
	await page.waitForTimeout(wait);
	const path = `docs/screenshots/${name}.jpg`;
	await page.screenshot({ path, type: 'jpeg', quality: 80, ...NO_VERSION });
};
const shoot = async (page: Page, name: string, address: string) => {
	await page.goto(address);
	await snap(page, name, 1500); // a few frames of the previews
};

test('screenshots', async ({ page, request, ledfx }) => {
	test.setTimeout(120_000);
	const beat = await playBeat(ledfx.url, 'Kitchen radio');
	await page.waitForTimeout(300);
	await chooseInput(ledfx.url, 'Kitchen radio');
	await request.put(`/api/v2/virtuals/${DESK}/effect`, { data: { type: 'gradient' } });
	await shoot(page, 'lights-dark', '/#/');
	await shoot(page, 'light-strip-dark', `/#/lights/${SHELF}`);
	await shoot(page, 'light-matrix-dark', `/#/lights/${PANEL}`);
	await page.goto(`/#/lights/${DESK}`);
	await page.locator('[data-field="gradient"] [aria-haspopup="dialog"][aria-labelledby]').click();
	await page.locator('[data-slot=popover-content]').getByRole('button').first().click();
	await snap(page, 'gradient-dark');
	await shoot(page, 'light-settings-dark', `/#/light-settings/${ROOM}`);
	const look = 'linear-gradient(90deg, rgb(0, 255, 255) 0%, rgb(255, 0, 178) 100%)';
	await request.post('/api/v2/gradients', { data: { name: 'Harbour', value: look } });
	await request.post('/api/v2/colors', { data: { name: 'Dusk', value: '#4b0082' } });
	await shoot(page, 'colors-dark', '/#/colors');
	await saveScenes(page);
	await page.reload(); // without the messages about saving
	const scenes: { id: string }[] = await (await request.get('/api/v2/scenes')).json();
	const items = scenes.map(({ id: scene_id }, i) => ({
		scene_id,
		...(i === 1 && { duration_ms: 90_000 })
	}));
	const data = { name: 'Friday', items, default_duration_ms: 30_000 };
	const { id } = await (await request.post('/api/v2/playlists', { data })).json();
	await request.post(`/api/v2/playlists/${id}/start`);
	await shoot(page, 'playlist-dark', `/#/playlists/${id}`);
	await shoot(page, 'scenes-dark', '/#/scenes');
	await request.post('/api/v2/playlist-player/stop');
	await page.getByRole('button', { name: m.shared_save_scene() }).click();
	await snap(page, 'save-scene-dark');
	await request.put(`/api/v2/virtuals/${DESK}/effect`, { data: { type: 'energy' } });
	await shoot(page, 'audio-dark', '/#/audio');
	await shoot(page, 'now-playing-dark', '/#/now-playing');
	await shoot(page, 'add-sound-server-dark', '/#/add-sound-server');
	await shoot(page, 'light-layout-dark', `/#/light-layout/${ROOM}`);
	await request.put(`/api/v2/virtuals/${PANEL}/effect`, { data: { type: 'gifplayer' } });
	await page.goto(`/#/lights/${PANEL}`);
	await page.locator('[data-field="image_location"] button[aria-labelledby]').click();
	await snap(page, 'pictures-dark', 2000);
	await request.put(`/api/v2/virtuals/${PANEL}/effect`, { data: { type: 'equalizer2d' } });
	await shoot(page, 'log-dark', '/#/log');
	const venue = await request.post('/api/v2/pad-sets', { data: { name: 'Stage' } });
	const stage = (await venue.json()).id;
	await request.patch(`/api/v2/pad-sets/${stage}`, { data: { virtual_ids: [PANEL] } });
	await shoot(page, 'venue-dark', `/#/pads/${stage}`);
	await shoot(page, 'settings-dark', '/#/settings');
	await shoot(page, 'about-dark', '/#/about');
	const qlc = await startQlc([
		{ id: 1, typeId: BUTTON, caption: 'Strobe', actionType: FLASH },
		{ id: 2, typeId: SLIDER, caption: 'Master' }
	]);
	const config = { name: 'QLC+', ip_address: '127.0.0.1', port: qlc.port };
	const made = await request.post('/api/v2/integrations', {
		data: { type: 'qlc', config, active: true }
	});
	const integration = (await made.json()).id;
	for (const [i, value] of scenes.map(({ id }) => id).entries()) {
		const values = [
			{ widget_id: '1', value: i === 2 ? 255 : 0 },
			{ widget_id: '2', value: 100 + 70 * i }
		];
		const filters = [{ name: 'scene_id', value }];
		await request.post(`/api/v2/integrations/${integration}/listeners`, {
			data: { event_type: 'scene_activated', filters, values }
		});
	}
	await shoot(page, 'integration-dark', `/#/integrations/${integration}`);
	await request.delete(`/api/v2/integrations/${integration}`);
	qlc.stop();
	await shoot(page, 'devices-dark', '/#/devices');
	await shoot(page, 'add-device-dark', '/#/add-device');
	await shoot(page, 'add-device-form-dark', '/#/add-device/e131');
	await page.goto('/#/devices');
	await page.getByRole('link', { name: 'Desk', exact: true }).first().click();
	await choose(page, 'Desk', m.action_remove_more());
	await snap(page, 'remove-device-dark');
	await page.emulateMedia({ colorScheme: 'light' });
	await shoot(page, 'lights-light', '/#/');
	await shoot(page, 'light-matrix-light', `/#/lights/${PANEL}`);
	await page.emulateMedia({ colorScheme: 'dark' });
	await page.setViewportSize({ width: 390, height: 844 });
	await shoot(page, 'lights-phone', '/#/');
	await shoot(page, 'device-phone', '/#/add-device');
	await shoot(page, 'light-phone-effects', `/#/lights/${PANEL}`);
	await page.getByRole('button', { name: m.light_page_settings(), exact: true }).click();
	await snap(page, 'light-phone-settings');
	beat.stop();
});

async function saveScenes(page: Page) {
	for (const [name, preset] of [
		['Evening', undefined],
		['Film night', 'AprilNight'],
		['Party', m.presets_default()]
	]) {
		if (preset) {
			await page.goto(`/#/lights/${PANEL}`);
			const button = page.getByRole('button', { name: preset, exact: true });
			await button.click();
			await expect(button).toHaveAttribute('aria-pressed', 'true');
			await page.goto(`/#/lights/${DESK}`);
			await page
				.getByRole('region', { name: m.shared_presets() })
				.getByRole('button')
				.nth(name === 'Party' ? 3 : 5)
				.click();
			await page.waitForTimeout(500);
		}
		await page.goto('/#/scenes');
		await page.getByRole('button', { name: m.shared_save_scene() }).click();
		await page.getByRole('textbox', { name: m.shared_name() }).fill(name!);
		await page.getByRole('button', { name: m.action_save(), exact: true }).click();
		await expect(page.getByRole('dialog')).toBeHidden();
	}
}
