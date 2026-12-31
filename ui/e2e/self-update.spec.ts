// LedFx updates itself. What it does is made up here: a real update needs its setup on Windows.
import type { Page } from '@playwright/test';
import type { components } from '../src/lib/api/generated/v2';
import { faults } from './fixtures/faults';
import { expect, read, test } from './fixtures/ledfx';
import { newer, type Updates } from './fixtures/newer';
import { goAway, noticesOf } from './fixtures/searches';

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
	failure_message: null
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

test('updates itself after one press, which can be cancelled while it downloads', async ({
	page
}) => {
	const { asked, now } = await updatable(page);
	await page.goto('/#/');
	await page.getByRole('button', { name: 'Update…' }).click();
	const dialog = page.getByRole('dialog', { name: 'LedFx 99.0.0' });
	const update = dialog.getByRole('button', { name: 'Update now' });
	const cancel = dialog.getByRole('button', { name: 'Cancel' });
	await expect(dialog).toContainText('Your lights go dark for about ten seconds.');
	expect(asked).toEqual([]);

	await update.click();
	now({ progress: { doing: 'downloading', percent: 42 } });
	await expect(dialog).toContainText('42%');
	expect(await faults(page)).toEqual([]);
	await cancel.click();
	await expect(update).toBeVisible();
	await expect(dialog.getByRole('alert')).toBeHidden();
	expect(asked).toEqual(['install', 'cancel']);
});

test('says how far it is, that LedFx is away, and that it is done', async ({ page, request }) => {
	const { now, knows } = await updatable(page);
	await page.goto('/#/');
	await page.getByRole('button', { name: 'Update…' }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('button', { name: 'Update now' }).click();
	// It goes on without the dialog.
	await page.keyboard.press('Escape');
	await expect(page.getByText('LedFx is updating itself.')).toBeVisible();
	now({ can_cancel: false, progress: { doing: 'installing', percent: null } });
	await page.getByRole('button', { name: 'Update…' }).click();
	await expect(dialog).toContainText('Installing…');
	await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeHidden();
	now({ status: 'succeeded', can_cancel: false });
	await expect(dialog).toContainText('This page comes back when it is done.');
	const isBack = await goAway(page);
	await page.keyboard.press('Escape');
	const away = page.getByRole('main').getByText('This page comes back when it is done.');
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
	await expect(page.getByRole('heading', { name: 'Lights', level: 1 })).toBeVisible();
	await expect(notice).toBeHidden();
});

test('a page that is opened meanwhile sees it, and why it did not go', async ({ page }) => {
	const { asked, now, knows } = await updatable(page);
	knows({ install_job_id: 'job_update' });
	await page.goto('/#/');
	const box = page.getByRole('region', { name: 'LedFx 99.0.0 is out' });
	await expect(box).toContainText('LedFx is updating itself.');
	await box.getByRole('button', { name: 'Update…' }).click();
	const dialog = page.getByRole('dialog');
	await expect(dialog).toContainText('Downloading…');
	const detail = 'The download broke off.';
	const problem = { type: 'about:blank', title: 'Unavailable', status: 503, detail } as never;
	knows({ install_job_id: null });
	now({ status: 'failed', problem });
	await expect(dialog.getByRole('alert')).toHaveText(detail);
	await dialog.getByRole('button', { name: 'Later' }).click();
	await expect(box.getByRole('alert')).toHaveText(detail);
	await box.getByRole('button', { name: 'Close until the next version' }).click();
	await expect(box).toBeHidden();

	// It failed after LedFx had ended: the old one is back, and knows why.
	const failure_reason = 'LedFx 99.0.0 couldn’t be installed.';
	knows({ last_install: { ...LAST, succeeded: false, failure_reason } });
	await page.getByRole('button', { name: 'Show', exact: true }).click();
	await expect(box.getByRole('alert')).toHaveText(failure_reason);
	await box.getByRole('button', { name: 'Close until the next version' }).click();
	await page.reload();
	await expect(page.getByRole('heading', { name: 'Lights', level: 1 })).toBeVisible();
	await expect(box).toBeHidden();
	expect(asked).toEqual([]);

	// Also while GitHub is silent, and nobody knows what is newer.
	const started_at = '2026-12-27T12:00:00Z';
	const later = { ...LAST, started_at, succeeded: false, failure_reason };
	knows({ status: 'check_failed', latest: null, last_install: later });
	const alone = page.getByRole('region', { name: 'LedFx couldn’t update itself' });
	await page.getByRole('button', { name: 'Show', exact: true }).click();
	await expect(alone.getByRole('alert')).toHaveText(failure_reason);
	await alone.getByRole('button', { name: 'Close' }).click();
	await expect(alone).toBeHidden();
});

test('says why it can’t now, and how to get it otherwise', async ({ page }) => {
	const { knows } = await updatable(page);
	const being = { key: 'update_being_checked', params: {} };
	const checking = 'LedFx is checking the new version.';
	knows({ can_install: false, cannot_install_reason: checking, cannot_install_message: being });
	await page.goto('/#/');
	await page.getByRole('button', { name: 'What’s new' }).click();
	const dialog = page.getByRole('dialog');
	await expect(dialog).toContainText(checking);
	await expect(dialog.getByRole('button', { name: 'Update now' })).toBeDisabled();
	await expect(dialog.getByRole('link', { name: 'Go to the download' })).toBeHidden();

	const reason = 'It didn’t pass LedFx’s check.';
	const refused = { key: 'update_not_accepted', params: { version: '99.0.0' } };
	knows({ cannot_install_reason: reason, cannot_install_message: refused });
	await expect(dialog).toContainText(reason);
	await expect(dialog.getByRole('button', { name: 'Update now' })).toBeHidden();
	await expect(dialog.getByRole('link', { name: 'Go to the download' })).toBeVisible();
});

test('a LedFx that goes away while it downloads is just gone', async ({ page }) => {
	await updatable(page);
	await page.goto('/#/');
	await page.getByRole('button', { name: 'Update…' }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('button', { name: 'Update now' }).click();
	await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeVisible();
	const isBack = await goAway(page);
	// Nobody knows whether it goes on. Cancelling doesn't reach LedFx.
	await expect(dialog).toContainText('Connection to LedFx lost');
	await expect(dialog.getByRole('progressbar')).toBeHidden();
	await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeHidden();
	await page.keyboard.press('Escape');
	await expect(page.getByRole('main').getByText('Connection to LedFx lost')).toBeVisible();
	await expect(page.getByText('LedFx is updating itself.')).toBeHidden();
	await expect(page.getByText('This page comes back when it is done.')).toBeHidden();
	isBack();
});
