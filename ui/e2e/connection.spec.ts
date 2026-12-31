import { expect, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

test('notices a connection that died without a close, and connects again', async ({ page }) => {
	// The first connection stops carrying anything, as after a phone slept. It stays open.
	let dead = false;
	let connections = 0;
	// The next one is there in no time, so it waits until somebody has seen that the first is gone.
	let seen = () => {};
	const wasSeen = new Promise<void>((done) => (seen = done));
	await page.routeWebSocket('**/api/v2/websocket', async (socket) => {
		const isFirst = connections++ === 0;
		if (!isFirst) await wasSeen;
		const server = socket.connectToServer();
		socket.onMessage((message) => {
			if (!(dead && isFirst)) server.send(message);
		});
		server.onMessage((message) => {
			if (!(dead && isFirst)) socket.send(message);
		});
	});
	await page.goto('/#/');
	const reconnecting = page.getByText(m.shared_connection_lost());
	await expect(page.getByRole('heading', { name: m.page_lights(), level: 1 })).toBeVisible();
	await expect(reconnecting).toHaveCount(0);

	dead = true;
	await page.evaluate(() => window.dispatchEvent(new Event('online')));
	await expect(reconnecting.first()).toBeVisible({ timeout: 10_000 });
	seen();
	await expect(reconnecting).toHaveCount(0);
	expect(connections).toBe(2);
});

test('says that LedFx doesn’t answer when it hangs, and goes on when it answers after all', async ({
	page
}) => {
	await page.clock.install();
	let go = () => {};
	const answers = new Promise<void>((done) => (go = done));
	await page.route('**/api/v2/**', async (route) => {
		await answers;
		await route.continue();
	});
	await page.goto('/#/');
	await expect(page.getByText(m.shared_loading(), { exact: true })).toBeVisible();
	const hangs = page.getByRole('heading', { name: m.app_shell_no_answer() });
	await expect(hangs).toBeHidden();
	await page.clock.runFor(10_000);
	await expect(hangs).toBeVisible();
	go();
	await expect(page.getByRole('heading', { name: m.page_lights(), level: 1 })).toBeVisible();
});
