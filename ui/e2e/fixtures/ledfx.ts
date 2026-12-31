import {
	type APIRequestContext,
	expect,
	type Locator,
	type Page,
	test as base
} from '@playwright/test';
import { FIXTURE_CONFIG, startLedfx, type Running } from '../../scripts/ledfx.ts';
import type { components } from '../../src/lib/api/generated/v2';
import { m } from '../../src/lib/paraglide/messages.js';

export { expect } from '@playwright/test';

/** Every test talks to a real LedFx that serves the built UI. The tests of a worker share one. */
export const test = base.extend<{ mayThrow: boolean }, { config: string; ledfx: Running }>({
	config: [FIXTURE_CONFIG, { option: true, scope: 'worker' }],
	ledfx: [
		async ({ config }, use) => {
			const ledfx = await startLedfx({ config });
			await use(ledfx);
			await ledfx.stop();
		},
		{ scope: 'worker', timeout: 90_000 }
	],
	baseURL: async ({ ledfx }, use) => use(ledfx.url),
	/**
	 * Windows open without motion. While one moves, Playwright scrolls the page to what it wants to
	 * click, and a popover then jumps to the other side of its field: the click lands beside it.
	 */
	context: async ({ context }, use) => {
		await context.addInitScript(() =>
			addEventListener('DOMContentLoaded', () => {
				const style = document.createElement('style');
				style.textContent = '[data-state] { animation-duration: 0s !important }';
				document.head.append(style);
			})
		);
		await use(context);
	},
	/** For a browser in which the page can't start: its script throws there. */
	mayThrow: [false, { option: true }],
	/** The page uses API v2 only and throws no error, whatever a test does with it. */
	page: async ({ page, mayThrow }, use) => {
		const others: string[] = [];
		const look = (each: { url(): string }) => {
			const { pathname } = new URL(each.url());
			if (pathname.includes('/api/') && !pathname.includes('/api/v2/')) others.push(pathname);
		};
		page.on('request', look);
		page.on('websocket', look);
		const errors: string[] = [];
		page.on('pageerror', (error) => errors.push(error.stack ?? error.message));
		await use(page);
		// An answer that a test makes up may still be under way: it is of no use any more.
		if (!page.isClosed()) await page.unrouteAll({ behavior: 'ignoreErrors' });
		expect(others, 'asked of another API than v2').toEqual([]);
		if (!mayThrow) expect(errors, 'errors that nothing in the page caught').toEqual([]);
	}
});

/** What LedFx answers to a GET. */
export async function read(request: APIRequestContext, path: string) {
	return (await request.get(path)).json();
}

export type Light = components['schemas']['Virtual'];
export const lights = (request: APIRequestContext): Promise<Light[]> =>
	read(request, '/api/v2/virtuals');
export const lightNamed = async (request: APIRequestContext, name: string) =>
	(await lights(request)).find((light) => light.name === name)!;

/** Removes what the page is about: by its menu, and then in the dialog that asks. */
export async function removeAndConfirm(page: Page) {
	const title = await page.getByRole('heading', { level: 1 }).innerText();
	await choose(page, title, m.action_remove_more());
	await page.getByRole('dialog').getByRole('button', { name: m.action_remove() }).click();
}

/** Takes an item of the menu of a thing, by its name. */
export async function choose(
	page: Page,
	name: string,
	item: string,
	within: Locator | Page = page
) {
	await within.getByRole('button', { name: m.shared_more_for({ name }), exact: true }).click();
	await page.getByRole('menuitem', { name: item }).click();
}

/** The ids in ledfx-config.json: opaque, so nothing can work by guessing one from a name. */
export const SHELF = 'vrt_c5n8t1wv4z';
export const DESK = 'vrt_9r4gj6hx3m';
export const PANEL = 'vrt_1zk7p0sd5t';
export const ROOM = 'vrt_e2v9fm8a6k';
