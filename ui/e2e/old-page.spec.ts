import { startProxy } from '../scripts/services.ts';
import { expect, test } from './fixtures/ledfx';

for (const [address, heading] of [
	['#/Scenes', 'Scenes'],
	['#/Integrations?', 'Settings'],
	['#/device/wled-shelf', 'Desk'],
	['#/visualiser', 'Desk']
] as const) {
	test(`${address}, a bookmark of LedFx 2's page, leads somewhere`, async ({ page }) => {
		await page.goto(`/${address}`);
		await expect(page.getByRole('heading', { name: heading, exact: true }).first()).toBeVisible();
	});
}

// LedFx 2 didn't say how long a browser may keep its page: this one is long enough unchanged to be
// taken from the cache without asking.
const KEPT = { 'content-type': 'text/html', 'last-modified': 'Thu, 01 Jan 2026 00:00:00 GMT' };
const SCRIPT = { 'content-type': 'text/javascript' };
const OLD_SCRIPT = '/static/js/main.95c8873b.js';
const oldPage = (more = '') =>
	`<!doctype html><title>LedFx 2</title><script defer src="${OLD_SCRIPT}"></script>${more}<h1></h1>`;
const writes = "document.querySelector('h1').textContent = 'The page of LedFx 2'";

test('a browser that kept only the page of LedFx 2, not its script, gets this one', async ({
	context,
	ledfx
}) => {
	let isUpdated = false;
	const server = await startProxy(ledfx.url, '', (path) => {
		if (isUpdated) return undefined;
		if (path === '/') return { headers: KEPT, body: oldPage() };
		const headers = { ...SCRIPT, 'cache-control': 'no-store' };
		return path === OLD_SCRIPT ? { headers, body: writes } : undefined;
	});
	const before = await context.newPage();
	await before.goto(server.url);
	await expect(before.getByRole('heading', { name: 'The page of LedFx 2' })).toBeVisible();
	await before.close();

	isUpdated = true;
	const after = await context.newPage();
	await after.goto(`${server.url}#/Scenes`);
	await expect(after.getByRole('heading', { name: 'Scenes', level: 1 })).toBeVisible();
	server.stop();
});

test('a server in between that goes on with the page of LedFx 2 starts no endless reload', async ({
	page,
	ledfx
}) => {
	let visits = 0;
	const server = await startProxy(ledfx.url, '', (path) => {
		if (path !== '/') return undefined;
		visits++;
		return { headers: { ...KEPT, 'cache-control': 'no-store' }, body: oldPage() };
	});
	await page.goto(server.url);
	await expect.poll(() => visits).toBe(2);
	await page.waitForTimeout(1000);
	expect(visits).toBe(2);
	server.stop();
});

test('the service worker of LedFx 2 makes way, and takes its page along', async ({
	context,
	ledfx
}) => {
	const register = "<script>navigator.serviceWorker.register('serviceWorker.js')</script>";
	const worker = "self.addEventListener('activate', (event) => event.waitUntil(clients.claim()))";
	let isUpdated = false;
	const server = await startProxy(ledfx.url, '', (path) => {
		if (isUpdated) return undefined;
		if (path === '/') return { headers: KEPT, body: oldPage(register) };
		if (path === OLD_SCRIPT) return { headers: { ...KEPT, ...SCRIPT }, body: writes };
		return path === '/serviceWorker.js' ? { headers: SCRIPT, body: worker } : undefined;
	});
	const before = await context.newPage();
	await before.goto(server.url);
	await before.waitForFunction(() => navigator.serviceWorker.controller !== null);
	await before.close();

	isUpdated = true;
	const after = await context.newPage();
	await after.goto(`${server.url}#/Scenes`);
	await expect(after.getByRole('heading', { name: 'Scenes', level: 1 })).toBeVisible();
	await expect(after).toHaveURL(`${server.url}#/Scenes`);
	const left = await after.evaluate(
		async () => (await navigator.serviceWorker.getRegistrations()).length
	);
	expect(left).toBe(0);
	server.stop();
});
