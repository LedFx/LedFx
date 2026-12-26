import type { BrowserContext, Page } from '@playwright/test';
import { startProxy } from '../scripts/services.ts';
import { expect, test } from './fixtures/ledfx';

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

/** Opens the page of LedFx 2, with its service worker. Then LedFx is updated, at the same address. */
async function updateWithWorker(context: BrowserContext, ledfx: string) {
	const register = "<script>navigator.serviceWorker.register('serviceWorker.js')</script>";
	const worker = "self.addEventListener('activate', (event) => event.waitUntil(clients.claim()))";
	const asked: string[] = [];
	let isUpdated = false;
	const server = await startProxy(ledfx, '', (path) => {
		if (isUpdated) return void asked.push(path);
		if (path === '/') return { headers: KEPT, body: oldPage(register) };
		if (path === OLD_SCRIPT) return { headers: { ...KEPT, ...SCRIPT }, body: writes };
		return path === '/serviceWorker.js' ? { headers: SCRIPT, body: worker } : undefined;
	});
	const before = await context.newPage();
	await before.goto(server.url);
	await before.waitForFunction(() => navigator.serviceWorker.controller !== null);
	await before.close();
	isUpdated = true;
	return { ...server, asked };
}

/** How many there are. A page can't say while it loads again, as our worker makes it do once. */
const workersOf = (page: Page) =>
	page
		.evaluate(async () => (await navigator.serviceWorker.getRegistrations()).length)
		.catch(() => undefined);

test('the service worker of LedFx 2 makes way, and takes its page along', async ({
	context,
	ledfx
}) => {
	const server = await updateWithWorker(context, ledfx.url);
	const after = await context.newPage();
	await after.goto(`${server.url}#/Scenes`);
	await expect(after.getByRole('heading', { name: 'Scenes', level: 1 })).toBeVisible();
	await expect(after).toHaveURL(`${server.url}#/Scenes`);
	await expect.poll(() => workersOf(after)).toBe(0);

	const again = await context.newPage();
	await again.goto(`${server.url}#/Scenes`);
	await expect(again.getByRole('heading', { name: 'Scenes', level: 1 })).toBeVisible();
	server.stop();
});

test('a kept page of LedFx 2 without a service worker makes way at the second visit', async ({
	context,
	ledfx
}) => {
	const register = "<script>navigator.serviceWorker.register('serviceWorker.js')</script>";
	let isUpdated = false;
	let visits = 0;
	const server = await startProxy(ledfx.url, '', (path) => {
		if (isUpdated) return void (path === '/' && visits++);
		if (path === '/') return { headers: KEPT, body: oldPage(register) };
		if (path === OLD_SCRIPT) return { headers: { ...KEPT, ...SCRIPT }, body: writes };
		return path === '/serviceWorker.js' ? { headers: KEPT, body: 'not a script' } : undefined;
	});
	const visit = async () => {
		const page = await context.newPage();
		await page.goto(`${server.url}#/Scenes`);
		return page;
	};
	await expect((await visit()).getByRole('heading', { name: 'The page of LedFx 2' })).toBeVisible();

	isUpdated = true;
	const first = await visit();
	// The worker asks for the page, and removes itself.
	await expect.poll(() => visits).toBeGreaterThan(0);
	await expect.poll(() => workersOf(first)).toBe(0);
	const second = await visit();
	await expect(second.getByRole('heading', { name: 'Scenes', level: 1 })).toBeVisible();
	server.stop();
});

test('a login of the classic page goes on while that worker makes way', async ({
	context,
	ledfx
}) => {
	const server = await updateWithWorker(context, ledfx.url);
	const page = await context.newPage();
	const login = '/callback/?code=made-up';
	await page.goto(new URL(login, server.url).href);
	await expect
		.poll(() => page.evaluate(async () => !(await navigator.serviceWorker.getRegistration('/'))))
		.toBe(true);
	await page.waitForTimeout(1000);
	// A second visit would use its code up.
	expect(server.asked.filter((path) => path === login)).toHaveLength(1);
	await expect(page.locator('#root')).not.toBeEmpty();
	server.stop();
});

test('the service worker of the classic page leaves this page alone', async ({
	context,
	ledfx
}) => {
	const classic = await context.newPage();
	await classic.goto(`${ledfx.url}/classic/`);
	const scopes = () =>
		classic.evaluate(async () =>
			(await navigator.serviceWorker.getRegistrations()).map(({ scope }) => new URL(scope).pathname)
		);
	await expect.poll(scopes).toEqual(['/classic/']);

	const page = await context.newPage();
	await page.goto(`${ledfx.url}/#/scenes`);
	await expect(page.getByRole('heading', { name: 'Scenes', level: 1 })).toBeVisible();
	expect(await page.evaluate(() => navigator.serviceWorker.controller)).toBeNull();
});
