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

const looks = (page: Page) =>
	page.evaluate(() => {
		const { colorScheme } = getComputedStyle(document.documentElement);
		// The page for playing live has its color on what is in the body.
		const all = [...document.querySelectorAll('body, #app > div')];
		const colors = all.map((each) => getComputedStyle(each).backgroundColor);
		return { colorScheme, color: colors.findLast((color) => color !== 'rgba(0, 0, 0, 0)') };
	});

for (const [chosen, system] of [
	['dark', 'light'],
	['light', 'dark'],
	['system', 'dark'],
	['system', 'light'],
	[undefined, 'dark'],
	[undefined, 'light']
] as const)
	test.describe(`${chosen ?? 'no'} theme, ${system} system`, () => {
		test.use({ colorScheme: system });
		test('the page has its colors before its script runs', async ({ page }) => {
			await page.addInitScript((mode) => {
				if (mode) localStorage.setItem('mode-watcher-mode', mode);
			}, chosen);
			const go = await hold(page, /\/static\/.*\.js$/);
			await page.goto('/#/', { waitUntil: 'commit' });
			await expect(page.locator('#app')).toBeAttached();
			await expect.poll(async () => (await looks(page)).color).toBeTruthy();
			const before = await looks(page);
			go();
			await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
			expect(before).toEqual(await looks(page));
		});
	});

test.describe('in the light theme', () => {
	test.use({ colorScheme: 'light' });
	test('the page for playing live is dark from the start', async ({ page }) => {
		const go = await hold(page, /\/static\/.*\.js$/);
		await page.goto('/#/live', { waitUntil: 'commit' });
		await expect(page.locator('#app')).toBeAttached();
		await expect.poll(async () => (await looks(page)).color).toBeTruthy();
		const { color } = await looks(page);
		go();
		await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
		expect(color).toBe((await looks(page)).color);
		// It is only that page.
		await page.getByRole('link', { name: m.live_page_leave() }).click();
		await expect(page.locator('html')).toHaveCSS('color-scheme', 'light');
	});
});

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

test('the menu is in its place before LedFx has answered', async ({ page }) => {
	const go = await hold(page, '**/api/v2/**');
	await page.goto('/#/not-there');
	await expect(page.getByRole('navigation')).toBeVisible();
	const menu = () =>
		page
			.getByRole('banner')
			.getByRole('button')
			.evaluateAll((all) => all.map((each) => each.getBoundingClientRect().y));
	const before = await menu();
	go();
	await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
	expect(await menu()).toEqual(before);
});
