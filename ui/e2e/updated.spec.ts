// LedFx goes away for an update, and comes back as another version.
import type { Page, WebSocketRoute } from '@playwright/test';
import { expect, SHELF, test } from './fixtures/ledfx';
import { isLit } from './fixtures/pixels';
import { m } from '../src/lib/paraglide/messages.js';

/** Lets a test cut the connection, and say which LedFx is there afterwards. */
async function updatable(page: Page) {
	let github_sha: string | undefined;
	let open: WebSocketRoute | undefined;
	let loads = 0;
	page.on('request', (request) => request.isNavigationRequest() && loads++);
	await page.routeWebSocket('**/api/v2/websocket', (socket) => {
		open = socket;
		socket.connectToServer();
	});
	await page.route('**/api/v2/system', async (route) => {
		if (github_sha === undefined || route.request().method() !== 'GET') return route.fallback();
		const response = await route.fetch().catch(() => undefined);
		// A page that loads again no longer wants the answer.
		if (response)
			await route.fulfill({ json: { ...(await response.json()), github_sha } }).catch(() => {});
	});
	return {
		loads: () => loads,
		/** Goes away, and comes back: the same, or as this commit. */
		async comesBack(commit = github_sha) {
			github_sha = commit;
			const read = page.waitForResponse('**/api/v2/system');
			await open!.close();
			await read;
		}
	};
}

const banner = (page: Page) => page.getByText(m.reload_notice_updated());

test('the page loads itself again when LedFx comes back as another version, once', async ({
	page
}) => {
	const { loads, comesBack } = await updatable(page);
	await page.goto(`/#/lights/${SHELF}`);
	const title = page.getByRole('heading', { name: 'Shelf strip', level: 1 });
	await expect(title).toBeVisible();

	await comesBack();
	await page.waitForTimeout(500); // for a reload that must not come
	expect(loads()).toBe(1);

	await comesBack('new');
	await expect.poll(loads).toBe(2);
	await expect(title).toBeVisible();

	await comesBack();
	await page.waitForTimeout(500);
	expect(loads()).toBe(2);
	await expect(banner(page)).toBeHidden();
});

test('a light on the whole screen loads itself again too, and stays there', async ({ page }) => {
	const { loads, comesBack } = await updatable(page);
	const address = `/#/full-screen/${SHELF}`;
	await page.goto(address);
	await expect.poll(() => isLit(page.getByTestId('preview'))).toBe(true);
	await comesBack('new');
	await expect.poll(loads).toBe(2);
	await expect.poll(() => isLit(page.getByTestId('preview'))).toBe(true);
	await expect(page).toHaveURL(address);
	await expect(page.locator('body')).toHaveText(/^\s*Shelf strip\s*$/); // for screen readers

	await comesBack();
	await page.keyboard.press('Escape');
	await expect(page.getByRole('navigation', { name: m.app_shell_main_navigation() })).toBeVisible();
	expect(loads()).toBe(2);
	await comesBack('newer');
	await expect.poll(loads).toBe(3);
});

test('it asks when something is unsaved, and loads once that is saved or left', async ({
	page
}) => {
	const { loads, comesBack } = await updatable(page);
	await page.goto('/#/devices/dev_7h3k9m2qpx');
	const form = page.getByRole('form', { name: m.shared_device_settings() });
	const name = form.locator('[data-field="name"]').getByRole('textbox');
	const before = 'Shelf strip';
	await expect(name).toHaveValue(before);

	await name.fill('Upstairs');
	await comesBack('new');
	await expect(banner(page)).toBeVisible();
	await expect(name).toHaveValue('Upstairs');
	await name.fill(before);
	await name.press('Tab');
	await page.getByRole('button', { name: m.reload_notice_load() }).click();
	await expect.poll(loads).toBe(2);
	await expect(name).toHaveValue(before);
	await expect(banner(page)).toBeHidden();

	await name.fill('Upstairs');
	await comesBack('newer');
	await expect(banner(page)).toBeVisible();
	await page.getByRole('link', { name: m.page_scenes() }).first().click();
	await page.getByRole('dialog').getByRole('button', { name: m.leave_dialog_leave() }).click();
	await expect.poll(loads).toBe(3);
	await expect(page.getByRole('heading', { name: m.page_scenes(), level: 1 })).toBeVisible();
});
