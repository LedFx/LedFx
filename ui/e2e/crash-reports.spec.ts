import type { APIRequestContext, Page } from '@playwright/test';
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
	await expect(question.getByRole('link', { name: 'an example' })).toHaveAttribute(
		'href',
		/\/api\/v2\/system\/crash-report-example$/
	);
	expect(await faults(page)).toEqual([]);

	await question.getByRole('button', { name: 'Close without an answer' }).click();
	await expect(question).toBeHidden();
	await page.reload();
	await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
	await expect(question).toBeHidden();
	expect(await stored(request)).toBeNull();
});

test('keeps the answer, which the settings can change', async ({ page, request }) => {
	await online(page, request);
	const no = page.getByRole('button', { name: "Don't send any" });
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

test('does not ask when LedFx is offline', async ({ page }) => {
	await page.goto('/#/');
	await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
	await expect(page.getByText('May LedFx report its faults?')).toBeHidden();
});
