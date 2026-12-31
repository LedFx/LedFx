import type { APIRequestContext, Page } from '@playwright/test';
import { pasted } from './fixtures/clipboard';
import { faults } from './fixtures/faults';
import { expect, read, test } from './fixtures/ledfx';
import { newer } from './fixtures/newer';
import { online } from './fixtures/online';
import { m } from '../src/lib/paraglide/messages.js';

const stored = async (request: APIRequestContext) => {
	const { check_for_updates, crash_reports } = await read(request, '/api/v2/config');
	return { check_for_updates, crash_reports };
};
const answer = (request: APIRequestContext, data: object) =>
	request.patch('/api/v2/config', { data });
const NONE = { check_for_updates: null, crash_reports: null };
const asks = (page: Page, count: number) =>
	page.getByRole('region', { name: m.first_questions_title({ count }) });
const both = (page: Page) => asks(page, 2);
const one = (page: Page) => asks(page, 1);

test.afterEach(async ({ request }) => {
	await answer(request, NONE);
});

test('asks once what LedFx may send by itself, and takes no answer as a no', async ({
	page,
	request
}) => {
	await online(page, request);
	await page.goto('/#/');
	await expect(both(page)).toBeVisible();
	expect(await faults(page)).toEqual([]);
	for (const box of await both(page).getByRole('checkbox').all())
		await expect(box).not.toBeChecked();

	// It isn't in the way elsewhere.
	await page.getByRole('link', { name: 'Devices' }).click();
	await expect(page.getByRole('heading', { name: 'Devices', level: 1 })).toBeVisible();
	await expect(both(page)).toBeHidden();
	await page.getByRole('link', { name: 'Lights', exact: true }).click();

	await both(page).getByRole('button', { name: 'Close without an answer' }).click();
	await expect(both(page)).toBeHidden();
	await page.reload();
	await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
	await expect(both(page)).toBeHidden();
	expect(await stored(request)).toEqual(NONE);
});

test('keeps both answers at once: an empty box is a no', async ({ page, request }) => {
	await online(page, request);
	await page.goto('/#/');
	await both(page).getByRole('checkbox', { name: 'Look for new versions' }).check();
	await both(page).getByRole('button', { name: 'Save' }).click();
	await expect(both(page)).toBeHidden();
	expect(await stored(request)).toEqual({ check_for_updates: true, crash_reports: false });
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();

	// Without its answers LedFx asks again on the next visit, and no box is ticked from before.
	await answer(request, NONE);
	await page.reload();
	await expect(both(page)).toBeVisible();
	for (const box of await both(page).getByRole('checkbox').all())
		await expect(box).not.toBeChecked();
});

test('asks only what is still open', async ({ page, request }) => {
	// As after LedFx's setup, where somebody has answered the other one.
	await answer(request, { check_for_updates: false });
	await online(page, request);
	await page.goto('/#/');
	await expect(one(page).getByRole('checkbox')).toHaveCount(1);
	await one(page).getByRole('checkbox', { name: 'Send crash reports' }).check();
	await one(page).getByRole('button', { name: 'Save' }).click();
	await expect(one(page)).toBeHidden();
	expect(await stored(request)).toEqual({ check_for_updates: false, crash_reports: true });

	await page.goto('/#/settings');
	const settings = page.getByRole('form', { name: 'LedFx settings' });
	const reports = settings.getByRole('switch', { name: 'Crash reports' });
	await expect(reports).toBeChecked();
	await reports.click();
	await settings.getByRole('button', { name: 'Save' }).click();
	await expect.poll(async () => (await stored(request)).crash_reports).toBe(false);
});

test('to save another setting is no answer', async ({ page, request }) => {
	await page.goto('/#/settings');
	const settings = page.getByRole('form', { name: 'LedFx settings' });
	const looks = settings.getByRole('switch', { name: 'Check for updates' });
	await expect(looks).not.toBeChecked();
	await settings.getByRole('switch', { name: 'Crash reports' }).click();
	await settings.getByRole('button', { name: 'Save' }).click();
	await expect
		.poll(() => stored(request))
		.toEqual({ check_for_updates: null, crash_reports: true });
});

test('Home Assistant looks for new versions itself, so that is no question there', async ({
	page,
	request
}) => {
	await online(page, request, 'home_assistant');
	await page.goto('/#/');
	await expect(one(page).getByRole('checkbox')).toHaveAccessibleName('Send crash reports');
	await page.goto('/#/about');
	await expect(page.getByRole('button', { name: 'Check for updates' })).toBeVisible();
	await expect(page.getByText(m.update_check_not_by_itself()).getByRole('button')).toBeHidden();
});

test('About says that LedFx does not look by itself, and turns it on', async ({
	page,
	request
}) => {
	await answer(request, { check_for_updates: false });
	await online(page, request);
	await page.goto('/#/about');
	const turnOn = page.getByText(m.update_check_not_by_itself()).getByRole('button');
	await expect(turnOn).toBeVisible();
	expect(await faults(page)).toEqual([]);
	await turnOn.click();
	await expect(turnOn).toBeHidden();
	await expect(page.getByText(m.update_check_by_itself())).toBeVisible();
	expect((await stored(request)).check_for_updates).toBe(true);
	// Somebody turns it off again on another page.
	await answer(request, { check_for_updates: false });
	await expect(turnOn).toBeVisible();
});

test('About says why turning that on failed, also while a newer LedFx is out', async ({
	page,
	request
}) => {
	await online(page, request);
	await newer(page, 'windows_setup');
	await page.route('**/api/v2/config', (route) =>
		route.request().method() === 'PATCH' ? route.abort() : route.fallback()
	);
	await page.goto('/#/about');
	await page.getByText(m.update_check_not_by_itself()).getByRole('button').click();
	await expect(page.getByText(m.errors_no_answer())).toBeVisible();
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
	await expect(both(page)).toBeHidden();
	await expect(one(page)).toBeHidden();
});
