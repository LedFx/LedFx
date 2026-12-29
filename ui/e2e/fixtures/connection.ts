import { expect, type Page } from '@playwright/test';

/** Its connection breaks, and the page is connected again at once. Call it before the page opens. */
export async function breaksOff(page: Page) {
	let connections = 0;
	let drop = () => {};
	await page.routeWebSocket('**/api/v2/websocket', (socket) => {
		connections++;
		socket.connectToServer();
		drop = () => void socket.close();
	});
	return async () => {
		const before = connections;
		drop();
		await expect.poll(() => connections).toBeGreaterThan(before);
	};
}
