// LedFx updates itself. What it does is made up here: a real update needs its setup on Windows.
import type { Page } from '@playwright/test';
import type { components } from '../src/lib/api/generated/v2';
import { faults } from './fixtures/faults';
import { expect, read, test } from './fixtures/ledfx';
import { newer, type Updates } from './fixtures/newer';
import { placesSeen, watchPlaces } from './fixtures/places';
import { goAway, noticesOf } from './fixtures/searches';
import { m } from '../src/lib/paraglide/messages.js';

type Job = components['schemas']['Job'];
const RUNNING: Job = {
	id: 'job_update',
	kind: 'install-update',
	status: 'running',
	can_cancel: true,
	progress: { doing: 'downloading', percent: 0 },
	problem: null,
	result: null
};
const LAST = {
	from_version: '3.0.0',
	to_version: '99.0.0',
	started_at: '2026-12-26T12:00:00Z',
	succeeded: true,
	failure_reason: null,
	failure_reason_message: null
} satisfies Updates['last_install'];

async function updatable(page: Page) {
	const tell = await noticesOf(page);
	const change = await newer(page, 'windows_setup');
	change({ can_install: true, cannot_install_reason: null });
	let job = RUNNING;
	const asked: string[] = [];
	const now = (changes: Partial<Job>) => {
		job = { ...RUNNING, ...changes };
		tell('job', job.id);
	};
	await page.route('**/api/v2/system/update/install', (route) => {
		asked.push('install');
		return route.fulfill({ status: 202, json: job });
	});
	await page.route('**/api/v2/jobs/job_update', (route) => route.fulfill({ json: job }));
	await page.route('**/api/v2/jobs/job_update/cancel', async (route) => {
		asked.push('cancel');
		await route.fulfill({ json: job });
		now({ status: 'cancelled' });
	});
	return {
		asked,
		now,
		knows: (changes: Partial<Updates>) => {
			change(changes);
			tell('update', null);
		}
	};
}

for (const address of ['/#/', '/#/about'])
	test(`asks on ${address} before it updates itself, which can be cancelled while it downloads`, async ({
		page
	}) => {
		const { asked, now } = await updatable(page);
		await page.goto(address);
		const press = page.getByRole('main').getByRole('button', { name: m.update_now_button() });
		await expect(press).toBeVisible();
		expect(asked).toEqual([]);
		// Neither a double click nor Enter says yes to what the window asks.
		await press.dblclick();
		const asks = page.getByRole('dialog', { name: m.update_dialog_ask({ version: '99.0.0' }) });
		// Beside the window, the second click closes it.
		await page.keyboard.press('Escape');
		await expect(asks).toBeHidden();
		await press.press('Enter');
		await expect(asks).toBeVisible();
		expect(asked).toEqual([]);
		const dialog = page.getByRole('dialog'); // its title changes
		const cancel = dialog.getByRole('button', { name: m.action_cancel() });
		const update = dialog.getByRole('button', { name: m.update_now_button() });
		await expect(dialog.getByText(m.update_now_about())).toBeVisible();
		await expect(update).toBeEnabled();
		await expect(update).not.toBeFocused();
		await page.keyboard.press('Enter');
		expect(await faults(page)).toEqual([]);
		expect(asked).toEqual([]);

		await update.click();
		await expect(cancel).toBeVisible();
		expect(asked).toEqual(['install']);
		await expect(dialog.getByText(m.update_now_about())).toBeVisible();
		now({ progress: { doing: 'downloading', percent: 42 } });
		await expect(dialog).toContainText('42%');
		expect(await faults(page)).toEqual([]);
		// The second press lands where the button is that would start it again.
		await cancel.dblclick();
		await expect(update).toBeVisible();
		await expect(dialog.getByRole('alert')).toBeHidden();
		expect(asked.filter((each) => each === 'install')).toHaveLength(1);
		await page.keyboard.press('Escape');
		await expect(press).toBeFocused();
	});

test('says how far it is, that LedFx is away, and that it is done', async ({ page, request }) => {
	const { now, knows } = await updatable(page);
	await page.goto('/#/');
	await page.getByRole('button', { name: m.update_now_button() }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('button', { name: m.update_now_button() }).click();
	await expect(dialog.getByRole('progressbar')).toBeVisible();
	// It goes on without the dialog.
	await page.keyboard.press('Escape');
	await expect(page.getByText(m.update_available_under_way(), { exact: true })).toBeVisible();
	now({ can_cancel: false, progress: { doing: 'installing', percent: null } });
	await page.getByRole('button', { name: m.update_button_progress() }).click();
	await expect(dialog).toContainText(m.update_now_installing());
	await expect(dialog.getByRole('button', { name: m.action_cancel() })).toBeHidden();
	now({ status: 'succeeded', can_cancel: false });
	await expect(dialog).toContainText(m.update_now_away());
	const isBack = await goAway(page);
	await page.keyboard.press('Escape');
	const away = page.getByRole('main').getByText(m.update_now_away());
	await expect(away).toBeVisible();

	knows({ status: 'up_to_date', current_version: '99.0.0', last_install: LAST });
	// It comes back as another version, so the page loads itself again.
	const system = await read(request, '/api/v2/system');
	await page.route('**/api/v2/system', (route) =>
		route.fulfill({ json: { ...system, github_sha: 'new' } })
	);
	isBack();
	const notice = page.getByRole('listitem').filter({ hasText: '99.0.0' });
	await expect(notice).toBeVisible({ timeout: 15_000 });
	await expect(away).toBeHidden();
	await page.reload();
	await expect(page.getByRole('heading', { name: m.page_lights(), level: 1 })).toBeVisible();
	await expect(notice).toBeHidden();
});

test('a page that is opened meanwhile sees it, and why it did not go', async ({ page }) => {
	const { asked, now, knows } = await updatable(page);
	knows({ install_job_id: 'job_update' });
	await page.goto('/#/');
	const box = page.getByRole('region', { name: m.shared_update_out({ version: '99.0.0' }) });
	await expect(box).toContainText(m.update_available_under_way());
	await box.getByRole('button', { name: m.update_button_progress() }).click();
	const dialog = page.getByRole('dialog');
	await expect(dialog).toContainText(m.update_now_downloading());
	const detail = 'The download broke off.';
	const problem = { type: 'about:blank', title: 'Unavailable', status: 503, detail } as never;
	knows({ install_job_id: null });
	now({ status: 'failed', problem });
	await expect(dialog.getByRole('alert')).toHaveText(detail);
	await dialog.getByRole('button', { name: m.update_now_later() }).click();
	await expect(box.getByRole('alert')).toHaveText(detail);
	await box.getByRole('button', { name: m.update_available_close() }).click();
	await expect(box).toBeHidden();

	// It failed after LedFx had ended: the old one is back, and knows why.
	const failure_reason = 'LedFx 99.0.0 couldn’t be installed.';
	knows({ last_install: { ...LAST, succeeded: false, failure_reason } });
	await page.getByRole('button', { name: m.action_show(), exact: true }).click();
	await expect(box.getByRole('alert')).toHaveText(failure_reason);
	await box.getByRole('button', { name: m.update_available_close() }).click();
	await page.reload();
	await expect(page.getByRole('heading', { name: m.page_lights(), level: 1 })).toBeVisible();
	await expect(box).toBeHidden();
	expect(asked).toEqual([]);

	// Also while GitHub is silent, and nobody knows what is newer.
	const started_at = '2026-12-27T12:00:00Z';
	const later = { ...LAST, started_at, succeeded: false, failure_reason };
	knows({ status: 'check_failed', latest: null, last_install: later });
	const alone = page.getByRole('region', { name: m.update_available_failed() });
	await page.getByRole('button', { name: m.action_show(), exact: true }).click();
	await expect(alone.getByRole('alert')).toHaveText(failure_reason);
	await alone.getByRole('button', { name: m.action_close() }).click();
	await expect(alone).toBeHidden();
});

test('says why it can’t now, and how to get it otherwise', async ({ page }) => {
	const { knows } = await updatable(page);
	const being = { key: 'update_being_checked', params: {} };
	const checking = 'LedFx is checking the new version.';
	knows({
		can_install: false,
		cannot_install_reason: checking,
		cannot_install_reason_message: being
	});
	await page.goto('/#/');
	await page.getByRole('button', { name: m.shared_whats_new() }).click();
	const dialog = page.getByRole('dialog');
	await expect(dialog).toContainText(checking);
	await expect(dialog.getByRole('button', { name: m.update_now_button() })).toBeDisabled();
	await expect(dialog.getByRole('link', { name: m.update_dialog_get() })).toBeHidden();

	const reason = 'It didn’t pass LedFx’s check.';
	const refused = { key: 'update_not_accepted', params: { version: '99.0.0' } };
	knows({ cannot_install_reason: reason, cannot_install_reason_message: refused });
	await expect(dialog).toContainText(reason);
	await expect(dialog.getByRole('button', { name: m.update_now_button() })).toBeHidden();
	await expect(dialog.getByRole('link', { name: m.update_dialog_get() })).toBeVisible();

	// Another try can end better.
	knows({ cannot_install_reason: checking, cannot_install_reason_message: being });
	await expect(dialog.getByRole('button', { name: m.action_try_again() })).toBeHidden();
	knows({
		cannot_install_reason: reason,
		cannot_install_reason_message: { key: 'update_not_downloaded', params: { version: '99.0.0' } }
	});
	const again = dialog.getByRole('button', { name: m.action_try_again() });
	await expect(again).toBeVisible();
	await page.route('**/api/v2/system/update/check', async (route) => {
		knows({ can_install: true, cannot_install_reason: null, cannot_install_reason_message: null });
		await route.fallback();
	});
	await again.click();
	await expect(dialog.getByRole('button', { name: m.update_now_button() })).toBeEnabled();
	await expect(again).toBeHidden();
	expect(await dialog.evaluate((each) => each.contains(document.activeElement))).toBe(true);
	knows({
		can_install: false,
		cannot_install_reason: reason,
		cannot_install_reason_message: refused
	});

	// About says it beside its button, and shows how in the same window.
	await page.goto('/#/about');
	const main = page.getByRole('main');
	await main.getByRole('button', { name: m.update_button_how() }).click();
	await expect(dialog).toContainText(reason);
	await page.keyboard.press('Escape');
	knows({ cannot_install_reason: checking, cannot_install_reason_message: being });
	await expect(main).toContainText(checking);
	await expect(main.getByRole('button', { name: m.update_now_button() })).toBeDisabled();
});

test('a LedFx that goes away while it downloads is just gone', async ({ page }) => {
	await updatable(page);
	await page.goto('/#/');
	await page.getByRole('button', { name: m.update_now_button() }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('button', { name: m.update_now_button() }).click();
	await expect(dialog.getByRole('progressbar')).toBeVisible();
	await expect(dialog.getByRole('button', { name: m.action_cancel() })).toBeVisible();
	const isBack = await goAway(page);
	// Nobody knows whether it goes on. Cancelling doesn't reach LedFx.
	await expect(dialog).toContainText(m.shared_connection_lost());
	await expect(dialog.getByRole('progressbar')).toBeHidden();
	await expect(dialog.getByRole('button', { name: m.action_cancel() })).toBeHidden();
	await page.keyboard.press('Escape');
	await expect(page.getByRole('main').getByText(m.shared_connection_lost())).toBeVisible();
	await expect(page.getByText(m.update_available_under_way(), { exact: true })).toBeHidden();
	await expect(page.getByText(m.update_now_away())).toBeHidden();
	isBack();
});

for (const address of ['/#/', '/#/about'])
	for (const width of [1440, 390, 320])
		test(`nothing on ${address} moves in ${width} pixels while LedFx updates itself`, async ({
			page
		}) => {
			await page.setViewportSize({ width, height: 800 });
			const { now, knows } = await updatable(page);
			await page.goto(address);
			const main = page.getByRole('main');
			const update = main.getByRole('button', { name: m.update_now_button() });
			await expect(update).toBeEnabled();
			await page.evaluate(() => document.fonts.ready);
			await watchPlaces(page);
			knows({ install_job_id: 'job_update' }); // as when somebody starts it on another page
			await expect(main.getByRole('button', { name: m.update_button_progress() })).toBeVisible();
			knows({ install_job_id: null });
			now({ status: 'cancelled' });
			await expect(update).toBeEnabled();
			expect(await placesSeen(page)).toHaveLength(1);
		});
