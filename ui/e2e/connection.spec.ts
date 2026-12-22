import { expect, test } from './fixtures/ledfx';

test('notices a connection that died without a close, and connects again', async ({ page }) => {
	// The first connection stops carrying anything, as after a phone slept. It stays open.
	let dead = false;
	let connections = 0;
	await page.routeWebSocket('**/api/v2/websocket', (socket) => {
		const isFirst = connections++ === 0;
		const server = socket.connectToServer();
		socket.onMessage((message) => {
			if (!(dead && isFirst)) server.send(message);
		});
		server.onMessage((message) => {
			if (!(dead && isFirst)) socket.send(message);
		});
	});
	await page.goto('/#/');
	const reconnecting = page.getByText('Reconnecting');
	await expect(page.getByRole('heading', { name: 'Lights', level: 1 })).toBeVisible();
	await expect(reconnecting).toHaveCount(0);

	dead = true;
	await page.evaluate(() => window.dispatchEvent(new Event('online')));
	await expect(reconnecting.first()).toBeVisible({ timeout: 10_000 });
	await expect(reconnecting).toHaveCount(0);
	expect(connections).toBe(2);
});
