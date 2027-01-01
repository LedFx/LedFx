import { readFileSync } from 'node:fs';
import type { Page } from '@playwright/test';
import { breaksOff } from './fixtures/connection';
import { faults } from './fixtures/faults';
import { expect, SHELF, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

const url = '**/api/v2/system/support-package?*';
const OF_A_RECORDING = ['recording.txt', 'recording.json', 'recording.log', 'frames.csv'];
const answered = (withRecording: boolean) => ({
	file_name: 'ledfx-support-2027-01-01.zip',
	files: [
		'read-me.txt',
		'about.json',
		'lights.json',
		'settings.json',
		'ledfx.log',
		...(withRecording ? OF_A_RECORDING : [])
	].map((name) => ({ name, text: 'A line.' })),
	zip_base64: ''
});
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true });
const placeOf = (page: Page, name: string) =>
	button(page, name).evaluate((it) => it.getBoundingClientRect().top + window.scrollY);

test.afterEach(({ request }) => request.delete('/api/v2/system/problem-recording'));

test('somebody makes the problem happen on another page, and saves the file', async ({
	page,
	request
}) => {
	await request.put(`/api/v2/virtuals/${SHELF}/effect`, { data: { type: 'rainbow' } });
	await page.goto('/#/log');
	await page.getByRole('link', { name: m.page_report_file() }).click();
	await button(page, m.report_file_start()).click();
	await expect(button(page, m.report_file_stop())).toBeVisible();
	await page.getByRole('link', { name: 'Lights' }).first().click();
	await expect(page.getByText(m.recording_notice())).toBeVisible();
	await page.reload(); // LedFx records, not the page
	await expect(page.getByText(m.recording_notice())).toBeVisible();

	const comes = page.waitForResponse(url);
	const download = page.waitForEvent('download');
	await button(page, m.report_file_stop()).click();
	const { file_name, files, zip_base64 } = await (await comes).json();
	expect((await download).suggestedFilename()).toBe(file_name);
	const saved = readFileSync(await (await download).path());
	expect(saved.equals(Buffer.from(zip_base64, 'base64'))).toBe(true);

	await expect(button(page, m.report_file_again())).toBeVisible();
	await expect(page.getByText(m.recording_notice())).toBeHidden();
	const names = files.map(({ name }: { name: string }) => name);
	expect(names).toEqual(expect.arrayContaining(OF_A_RECORDING));
	for (const { name, text } of files) {
		await page.getByRole('button', { name }).click();
		const shown = page.getByRole('region', { name, exact: true });
		// It stands there in blocks, and a line break between two is no text.
		const all = (await shown.textContent())!;
		expect(all.replaceAll('\n', ''), name).toBe(text.replaceAll('\n', ''));
		await page.getByRole('button', { name }).click();
	}
	expect(await faults(page)).toEqual([]);
	await expect(page.locator('a[href*="template=bug_report.yml"]')).toHaveAttribute(
		'href',
		/template=bug_report\.yml&version=/
	);
});

test('whoever presses twice doesn’t stop it, and a second page can', async ({ page, context }) => {
	await page.goto('/#/report-file');
	await button(page, m.report_file_start()).dblclick();
	await expect(button(page, m.report_file_stop())).toBeVisible();
	const second = await context.newPage();
	await second.goto('/#/report-file');
	await button(second, m.report_file_cancel()).click();
	for (const each of [second, page])
		await expect(button(each, m.report_file_start())).toBeVisible();
	await expect(page.getByText(m.report_file_lost())).toBeHidden();
});

test('the log shows at once, and the rest comes without moving anything', async ({ page }) => {
	await page.setViewportSize({ width: 390, height: 844 });
	const mayCome = Promise.withResolvers<void>();
	await page.route(url, async (route) => {
		const records = new URL(route.request().url()).searchParams.get('record') === 'true';
		if (records) await mayCome.promise;
		await route.fulfill({ json: answered(records) });
	});
	await page.goto('/#/report-file');
	await expect(page.getByRole('button', { name: 'ledfx.log' })).toBeVisible();
	await expect(button(page, m.report_file_save_button())).toBeEnabled();
	const place = await placeOf(page, m.report_file_save_button());
	mayCome.resolve();
	await expect(page.getByRole('button', { name: 'frames.csv' })).toBeVisible();
	expect(await placeOf(page, m.report_file_save_button())).toBe(place);
});

test('whoever got no file tries again', async ({ page, request }) => {
	await request.post('/api/v2/system/problem-recording/start');
	await page.goto('/#/report-file');
	await page.route(url, (route) => route.fulfill({ status: 500 }));
	await button(page, m.report_file_stop()).click();
	await expect(page.getByText(m.report_file_not_made())).toBeVisible();
	await page.unroute(url);
	const download = page.waitForEvent('download');
	await button(page, m.report_file_save_button()).click();
	await download;
	await expect(button(page, m.report_file_save_again())).toBeVisible();
});

test('whoever sees no files tries again, without a recording', async ({ page }) => {
	await page.route(url, (route) => route.fulfill({ status: 500 }));
	await page.goto('/#/report-file');
	const again = button(page, m.action_try_again());
	await expect(again).toBeVisible();
	await page.unroute(url);
	await again.click();
	await expect(page.getByRole('button', { name: 'ledfx.log' })).toBeVisible();
	await expect(again).toBeHidden();
});

test('the log stays when the rest fails, and the rest can be tried again', async ({ page }) => {
	let fails = true;
	await page.route(url, async (route) => {
		const records = new URL(route.request().url()).searchParams.get('record') === 'true';
		await route.fulfill(records && fails ? { status: 500 } : { json: answered(records) });
	});
	await page.goto('/#/report-file');
	const again = button(page, m.action_try_again());
	await expect(again).toBeVisible();
	await expect(page.getByRole('button', { name: 'ledfx.log' })).toBeVisible();
	await expect(page.getByText(m.report_file_short_recording())).toBeHidden();
	const place = await placeOf(page, m.report_file_save_button());
	fails = false;
	await again.click();
	await expect(page.getByRole('button', { name: 'frames.csv' })).toBeVisible();
	await expect(again).toBeHidden();
	expect(await placeOf(page, m.report_file_save_button())).toBe(place);
});

test('the page says when a restart took the recording', async ({ page, request }) => {
	await request.post('/api/v2/system/problem-recording/start');
	const breakOff = await breaksOff(page);
	await page.goto('/#/report-file');
	await expect(button(page, m.report_file_stop())).toBeVisible();
	const none = { state: 'none', started_at: null, duration_s: 0, longest_s: 600 };
	await page.route('**/api/v2/system/problem-recording', (route) =>
		route.fulfill({ json: { ...none, ended_by_itself: false } })
	);
	await breakOff();
	await expect(page.getByText(m.report_file_lost()).first()).toBeVisible();
	await expect(button(page, m.report_file_start())).toBeVisible();
});
