// What somebody sees of a page that they load again: nothing flashes, and nothing moves.
import type { Page, Route } from '@playwright/test';
import { expect, test } from './fixtures/ledfx';
import { goAway, noticesOf } from './fixtures/searches';
import { m } from '../src/lib/paraglide/messages.js';

/** Holds the answers to these until the returned function is called. */
async function hold(page: Page, url: string | RegExp) {
	let go = () => {};
	const isTime = new Promise<void>((done) => (go = done));
	await page.route(url, async (route: Route) => {
		await isTime;
		await route.continue().catch(() => {}); // the page may be gone
	});
	return go;
}

/** Whether the page has said since then that LedFx is gone, or was dimmed, if only for one frame. */
async function watchForLoss(page: Page) {
	await page.evaluate((text) => {
		const look = () => {
			const main = document.querySelector('main')!;
			const isDim = [...main.children].some(({ children }) =>
				[...children].some((each) => getComputedStyle(each).opacity !== '1')
			);
			if (isDim || main.innerText.includes(text)) sessionStorage.setItem('loss', 'seen');
			requestAnimationFrame(look);
		};
		look();
	}, m.shared_connection_lost());
	// It can be asked after a reload too.
	return () => page.evaluate(() => sessionStorage.getItem('loss') !== null);
}

test('a connection that is back at once was never away', async ({ page }) => {
	await page.clock.install();
	await noticesOf(page);
	await page.goto('/#/');
	await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
	const wasLost = await watchForLoss(page);
	await page.clock.pauseAt(Date.now() + 10_000);
	const isAgain = page.waitForResponse('**/api/v2/system');
	(await goAway(page))();
	await page.clock.runFor(600);
	await isAgain;
	await page.clock.runFor(2000);
	expect(await wasLost()).toBe(false);

	const isBack = await goAway(page);
	const says = page.getByRole('main').getByText(m.shared_connection_lost());
	await page.clock.runFor(2000);
	await expect(says).toBeVisible();
	expect(await wasLost()).toBe(true);
	isBack();
	await page.clock.runFor(10_000);
	await expect(says).toBeHidden();
});

test('a page that is being left says nothing of a lost connection', async ({ page, baseURL }) => {
	// Firefox closes the connection as soon as a page is left. Here every browser does.
	await page.addInitScript(() => {
		const open: WebSocket[] = [];
		window.WebSocket = class extends WebSocket {
			constructor(url: string | URL) {
				super(url);
				open.push(this);
			}
		};
		addEventListener('beforeunload', () => {
			open.forEach((socket) => socket.close());
			// The next one never opens.
			Object.assign(window, { WebSocket: class {} });
		});
	});
	await page.goto('/#/');
	await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
	const wasLost = await watchForLoss(page);
	const go = await hold(page, `${baseURL}/`);
	const isLoaded = page.waitForEvent('load');
	await page.evaluate(() => void setTimeout(() => location.reload()));
	await new Promise((done) => setTimeout(done, 2000)); // for a line that must not come
	go();
	await isLoaded;
	expect(await wasLost()).toBe(false);
});
