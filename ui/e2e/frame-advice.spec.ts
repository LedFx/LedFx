import { expect, SHELF, test } from './fixtures/ledfx';
import { faults } from './fixtures/faults';
import type { ServerMessages } from '../src/lib/api/generated/live-messages';

// A dummy light has no Wi-Fi: the measurements here are made up, in the shape that LedFx sends.
test('says why a light is slow, once the numbers have said so for a while', async ({ page }) => {
	await page.routeWebSocket(/\/api\/v2\/websocket$/, (socket) => {
		const server = socket.connectToServer();
		let timer: ReturnType<typeof setInterval>;
		socket.onMessage((message) => {
			const { id, type } = JSON.parse(String(message)) as { id: number; type: string };
			if (type !== 'subscribe_virtual_diagnostics') return server.send(message);
			const measured: ServerMessages['virtual_diagnostics'] = {
				type: 'virtual_diagnostics',
				id,
				fps: 61,
				target_fps: 62,
				sends_frames: true,
				render_ms_average: 1,
				render_ms_min: 1,
				render_ms_max: 1,
				longest_gap_ms: 17,
				late_ms_average: 0,
				late_ms_max: 1,
				slow_lane: false,
				devices: [
					{
						device_id: 'dev_7h3k9m2qpx',
						name: null,
						firmware_version: null,
						pixel_count: null,
						sent_fps: 61,
						fps: 60,
						signal_percent: 40,
						rssi_dbm: -80
					}
				]
			};
			timer = setInterval(() => socket.send(JSON.stringify(measured)), 1000);
		});
		socket.onClose(() => clearInterval(timer));
	});
	await page.goto(`/#/lights/${SHELF}`);
	const rate = page.getByLabel('Frames per second', { exact: true });
	const advice = page.getByRole('status').filter({ hasText: 'Wi-Fi signal' });
	await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
	await expect(advice).toBeHidden();
	await expect(rate).toBeHidden();
	await expect(advice).toContainText('The Wi-Fi signal to this light is weak.', {
		timeout: 10_000
	});
	await expect(rate).toContainText('61 a second');
	await expect(advice.getByRole('link', { name: 'What to do' })).toHaveAttribute(
		'href',
		/docs\.ledfx\.app\/en\/(stable|latest)\/troubleshoot\/network\.html/
	);
	expect(await faults(page)).toEqual([]);
});
