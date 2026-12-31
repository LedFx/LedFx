import { readFileSync } from 'node:fs';
import { breaksOff } from './fixtures/connection';
import { faults } from './fixtures/faults';
import { expect, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

const url = '**/api/v2/system/support-package';
/** LedFx records for some seconds before it answers: only one test waits for that. */
const answered = (log = 'A line.') => ({
	file_name: 'ledfx-support-2027-01-01.zip',
	files: [
		'read-me.txt',
		'about.json',
		'lights.json',
		'settings.json',
		'ledfx.log',
		'recording.txt',
		'recording.log',
		'frames.csv'
	].map((name) => ({ name, text: log })),
	zip_base64: ''
});

test('everything in the file for a report shows before somebody saves it', async ({ page }) => {
	const comes = page.waitForResponse(url);
	await page.goto('/#/log');
	await page.getByRole('link', { name: m.page_report_file() }).click();
	const save = page.getByRole('button', { name: m.report_file_save_button() });
	await expect(save).toBeDisabled();
	const place = await save.boundingBox();
	const answer = await comes;
	const { file_name, files, zip_base64 } = await answer.json();
	await expect(save).toBeEnabled();
	expect(await save.boundingBox(), 'nothing moves when it comes').toEqual(place);
	expect(files.length).toBeGreaterThan(0);
	for (const { name, text } of files) {
		await page.getByRole('button', { name }).click();
		const shown = page.getByRole('region', { name, exact: true });
		// It stands there in blocks, and a line break between two is no text.
		const all = (await shown.textContent())!;
		expect(all.replaceAll('\n', ''), name).toBe(text.replaceAll('\n', ''));
		await page.getByRole('button', { name }).click();
	}
	expect(await faults(page)).toEqual([]);

	const download = page.waitForEvent('download');
	await save.click();
	expect((await download).suggestedFilename()).toBe(file_name);
	const saved = readFileSync(await (await download).path());
	expect(saved.equals(Buffer.from(zip_base64, 'base64'))).toBe(true);
	await expect(page.locator('a[href*="template=bug_report.yml"]')).toHaveAttribute(
		'href',
		/template=bug_report\.yml&version=/
	);
});

test('the file is made again after somebody did again what doesn’t work', async ({ page }) => {
	await page.setViewportSize({ width: 390, height: 844 }); // a phone, where the time needs two lines
	await page.route(url, (route) => route.fulfill({ json: answered() }));
	await page.goto('/#/report-file');
	const again = page.getByRole('button', { name: m.report_file_again() });
	const save = page.getByRole('button', { name: m.report_file_save_button() });
	const made = page
		.getByRole('main')
		.getByRole('status')
		.filter({ hasText: /\d\d:\d\d/ });
	await expect(made).toBeVisible();
	const before = await made.innerText();
	await page.getByRole('button', { name: 'ledfx.log' }).click();
	const log = page.getByRole('region', { name: 'ledfx.log' });
	await expect(log).toBeVisible();
	// On the page, not in the window: the button for it is far above, so the page scrolls.
	const placeOf = () => save.evaluate((it) => it.getBoundingClientRect().top + window.scrollY);
	const place = await placeOf();

	await page.unroute(url);
	await page.route(url, (route) => route.abort());
	await again.click();
	await expect(page.getByText(m.report_file_not_made())).toBeVisible();
	await expect(made).toHaveText(before);
	await expect(save).toBeEnabled();

	await page.unroute(url);
	const mayCome = Promise.withResolvers<void>();
	await page.route(url, async (route) => {
		await mayCome.promise;
		await route.fulfill({ json: answered('It has the fault now.') });
	});
	await again.click();
	await expect(save).toBeDisabled();
	expect(await placeOf()).toBe(place);
	await page.waitForTimeout(1000); // the page shows the second it was made
	mayCome.resolve();
	await expect(log).toHaveText('It has the fault now.');
	await expect(made).not.toHaveText(before);
	expect(await placeOf()).toBe(place);
});

test('whoever got no file tries again, and nothing moves', async ({ page }) => {
	await page.route(url, (route) => route.fulfill({ status: 500 }));
	await page.goto('/#/report-file');
	const problem = page.getByRole('main').getByRole('alert');
	await expect(problem).toBeVisible();
	const save = page.getByRole('button', { name: m.report_file_save_button() });
	await expect(save).toBeDisabled();
	const place = await save.boundingBox();

	await page.unroute(url);
	await page.route(url, (route) => route.fulfill({ json: answered() }));
	await page.getByRole('button', { name: m.action_try_again() }).click();
	await expect(save).toBeEnabled();
	await expect(page.getByRole('button', { name: m.report_file_again() })).toBeEnabled();
	await expect(problem).toBeHidden();
	expect(await save.boundingBox()).toEqual(place);
});

test('LedFx makes the file once when the connection breaks meanwhile', async ({ page }) => {
	let asked = 0;
	const made = Promise.withResolvers<void>();
	await page.route(url, async (route) => {
		asked++;
		await made.promise;
		await route.fulfill({ json: answered() });
	});
	const breakOff = await breaksOff(page);
	await page.goto('/#/report-file');
	await expect.poll(() => asked).toBe(1);
	const isBack = page.waitForResponse('**/api/v2/virtuals');
	await breakOff();
	await isBack;
	made.resolve();
	await expect(
		page
			.getByRole('main')
			.getByRole('status')
			.filter({ hasText: /\d\d:\d\d/ })
	).toBeVisible();
	// What was asked for before it would come after it, and take its place.
	await page.evaluate(() => new Promise(requestAnimationFrame));
	expect(asked).toBe(1);
});
