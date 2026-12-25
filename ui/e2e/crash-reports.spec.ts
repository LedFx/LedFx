import type { APIRequestContext, Page } from '@playwright/test';
import { pasted } from './fixtures/clipboard';
import { faults } from './fixtures/faults';
import { expect, read, test } from './fixtures/ledfx';

// The tests run LedFx with --offline, where it sends nothing and the page doesn't ask.
async function online(page: Page, request: APIRequestContext) {
	const system = await read(request, '/api/v2/system');
	await page.route('**/api/v2/system', (route) =>
		route.request().method() === 'GET'
			? route.fulfill({ json: { ...system, offline: false } })
			: route.continue()
	);
}
const stored = async (request: APIRequestContext) =>
	(await read(request, '/api/v2/config')).crash_reports;

test('asks once whether LedFx may send crash reports, and takes no answer as none', async ({
	page,
	request
}) => {
	await online(page, request);
	await page.goto('/#/');
	const question = page.getByRole('region', { name: 'May LedFx report its faults?' });
	await expect(question).toBeVisible();
	expect(await faults(page)).toEqual([]);
	await expect(question).toContainText('Look at an example, or at all that LedFx sends.');

	// It isn't in the way elsewhere.
	await page.getByRole('link', { name: 'Devices' }).click();
	await expect(page.getByRole('heading', { name: 'Devices', level: 1 })).toBeVisible();
	await expect(question).toBeHidden();
	await page.getByRole('link', { name: 'Lights', exact: true }).click();

	await question.getByRole('button', { name: 'Close without an answer' }).click();
	await expect(question).toBeHidden();
	await page.reload();
	await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
	await expect(question).toBeHidden();
	expect(await stored(request)).toBeNull();
});

test('keeps the answer, which the settings can change', async ({ page, request }) => {
	await online(page, request);
	const no = page.getByRole('button', { name: 'Don’t send any' });
	await page.goto('/#/');
	await no.click();
	await expect(no).toBeHidden();
	expect(await stored(request)).toBe(false);
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();

	// LedFx tells of it when somebody makes it an open question again.
	await request.patch('/api/v2/config', { data: { crash_reports: null } });
	await page.getByRole('button', { name: 'Send reports' }).click();
	await expect(no).toBeHidden();
	expect(await stored(request)).toBe(true);

	await page.goto('/#/settings');
	const settings = page.getByRole('form', { name: 'LedFx settings' });
	const reports = settings.getByRole('switch', { name: 'Crash reports' });
	await expect(reports).toBeChecked();
	await expect(settings.getByRole('switch', { name: 'Check for updates' })).toBeChecked();
	await reports.click();
	await settings.getByRole('button', { name: 'Save' }).click();
	await expect.poll(() => stored(request)).toBe(false);
	await request.patch('/api/v2/config', { data: { crash_reports: null } });
});

test.describe('on a phone', () => {
	test.use({ viewport: { width: 320, height: 640 }, hasTouch: true, isMobile: true });

	test('shows an example of a report, to read and to copy', async ({ page, request }) => {
		await online(page, request);
		await page.goto('/#/');
		// As on http://192.0.2.1:8888, where the browser has no clipboard of its own.
		await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { value: undefined }));
		const open = page.getByRole('button', { name: 'an example' });
		await open.click();
		const dialog = page.getByRole('dialog', { name: 'An example of a crash report' });
		const report = dialog.getByRole('region', { name: 'The example report' });
		await expect(report).toContainText('\n  "');
		expect(await faults(page)).toEqual([]);
		const box = (await dialog.boundingBox())!;
		expect(box.x).toBeGreaterThanOrEqual(0);
		expect(box.y).toBeGreaterThanOrEqual(0);
		expect(box.x + box.width).toBeLessThanOrEqual(320);
		expect(box.y + box.height).toBeLessThanOrEqual(640);

		// The keyboard reaches it, to scroll.
		await dialog.getByRole('button', { name: 'Close' }).focus();
		await page.keyboard.press('Tab');
		await expect(report).toBeFocused();
		const text = await report.innerText();
		await dialog.getByRole('button', { name: 'Copy the example report' }).click();
		await expect(page.getByText('Copied', { exact: true })).toBeVisible();
		await page.keyboard.press('Escape');
		await expect(open).toBeFocused();
		expect((await pasted(page)).trim()).toBe(text.trim());
	});
});

test('does not ask when LedFx is offline', async ({ page }) => {
	await page.goto('/#/');
	await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
	await expect(page.getByText('May LedFx report its faults?')).toBeHidden();
});
