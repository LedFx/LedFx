import { pasted } from './fixtures/clipboard';
import { faults } from './fixtures/faults';
import { expect, test } from './fixtures/ledfx';
import { placesSeen, watchPlaces } from './fixtures/places';
import { noticesOf } from './fixtures/searches';
import { newer, RELEASE, type Updates } from './fixtures/newer';
import { m } from '../src/lib/paraglide/messages.js';

test('tells of a newer LedFx once, and what is new in it', async ({ page }) => {
	const tell = await noticesOf(page);
	const change = await newer(page, 'windows_zip');
	await page.goto('/#/');
	const box = page.getByRole('region', { name: m.shared_update_out({ version: '99.0.0' }) });
	await expect(box).toContainText(m.shared_update_have({ version: '3.0.0' }));
	expect(await faults(page)).toEqual([]);
	await box.getByRole('button', { name: m.shared_whats_new() }).click();
	const dialog = page.getByRole('dialog', { name: m.shared_ledfx_version({ version: '99.0.0' }) });
	// As it is written: nothing in it is taken for HTML.
	await expect(dialog.getByRole('region', { name: m.shared_whats_new() })).toHaveText(
		'- Faster - <b>Bolder</b>'
	);
	for (const name of [m.update_dialog_all(), m.update_dialog_get()])
		await expect(dialog.getByRole('link', { name })).toHaveAttribute('href', /tag\/v99\.0\.0$/);
	expect(await faults(page)).toEqual([]);
	await page.keyboard.press('Escape');

	await box.getByRole('button', { name: m.update_available_close() }).click();
	await expect(box).toBeHidden();
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
	await page.reload();
	const about = page.getByRole('link', { name: m.app_shell_newer({ version: '99.0.0' }) });
	await expect(about).toBeVisible();
	await expect(box).toBeHidden();
	await about.click();
	await expect(
		page.getByRole('status').filter({ hasText: '99.0.0' }).getByRole('button')
	).toBeVisible();

	const url = 'javascript:alert(1)';
	change({ latest: { version: '99.1.0', url, age_days: 0, notes: '' } });
	tell('update', null);
	await page.getByRole('status').filter({ hasText: '99.1.0' }).getByRole('button').click();
	await expect(
		page.getByRole('dialog', { name: m.shared_ledfx_version({ version: '99.1.0' }) })
	).toBeVisible();
	await expect(page.getByRole('dialog').getByRole('link')).toHaveCount(0);
	await page.keyboard.press('Escape');
	await page.getByRole('link', { name: m.page_lights(), exact: true }).click();
	await expect(
		page.getByRole('region', { name: m.shared_update_out({ version: '99.1.0' }) })
	).toBeVisible();
});

const COMMANDS: [Updates['installation'], string][] = [
	['docker', 'docker compose pull\ndocker compose up -d'],
	['uv_tool', 'uv tool upgrade ledfx']
];
for (const [installation, command] of COMMANDS)
	test(`gives the command to copy for ${installation}`, async ({ page }) => {
		await newer(page, installation);
		await page.goto('/#/about');
		const copy = page.getByRole('button', { name: m.update_dialog_copy() });
		await page.getByRole('button', { name: m.update_button_how() }).click();
		await expect(page.getByRole('dialog')).toContainText('It can’t.');
		await copy.click();
		await expect(page.getByText(m.copy_button_done(), { exact: true })).toBeVisible();
		await page.keyboard.press('Escape');
		expect((await pasted(page)).trim()).toBe(command);
	});

test('leads to the guide where LedFx came with pip', async ({ page }) => {
	await newer(page, 'python_package');
	await page.goto('/#/');
	await page.getByRole('button', { name: m.shared_whats_new() }).click();
	const guide = page.getByRole('dialog').getByRole('link', { name: m.update_dialog_guide() });
	await expect(guide).toHaveAttribute('href', /installing\.html$/);
});

test('leaves the telling to Home Assistant, but says it on About', async ({ page }) => {
	await newer(page, 'home_assistant');
	await page.goto('/#/about');
	await page.getByRole('status').filter({ hasText: '99.0.0' }).getByRole('button').click();
	await expect(page.getByRole('dialog')).toContainText(m.update_dialog_home_assistant());
	await page.keyboard.press('Escape');
	await expect(
		page.getByRole('link', { name: m.app_shell_newer({ version: '99.0.0' }) })
	).toBeHidden();
	await page.getByRole('link', { name: m.page_lights(), exact: true }).click();
	await expect(page.getByRole('heading', { name: m.page_lights(), level: 1 })).toBeVisible();
	await expect(page.getByText('99.0.0')).toBeHidden();
});

test('the dialog does not open again by itself, once there was nothing to show', async ({
	page
}) => {
	const tell = await noticesOf(page);
	const change = await newer(page, 'docker');
	await page.goto('/#/');
	const whatsNew = page.getByRole('button', { name: m.shared_whats_new() });
	await whatsNew.click();
	const dialog = page.getByRole('dialog');
	await expect(dialog).toBeVisible();
	change({ status: 'not_checked' }); // as after a restart, until LedFx has asked GitHub
	tell('update', null);
	await expect(dialog).toBeHidden();
	change({ status: 'available' });
	tell('update', null);
	await page.getByRole('button', { name: m.action_show(), exact: true }).click();
	await expect(whatsNew).toBeVisible();
	await page.waitForTimeout(300); // for a dialog that must not come
	await expect(dialog).toBeHidden();
});

test('news that somebody closed as a message is not there on the next visit', async ({ page }) => {
	const tell = await noticesOf(page);
	const change = await newer(page, 'docker');
	change({ status: 'not_checked' });
	await page.goto('/#/');
	const title = (name: string) => page.getByRole('heading', { name, level: 1 });
	await expect(title(m.page_lights())).toBeVisible();
	change({ status: 'available' });
	tell('update', null);
	const message = page
		.getByRole('listitem')
		.filter({ hasText: m.shared_update_out({ version: '99.0.0' }) });
	await message.getByRole('button', { name: m.action_close() }).click();
	await expect(message).toBeHidden();
	await page.getByRole('link', { name: m.page_scenes() }).first().click();
	await expect(title(m.page_scenes())).toBeVisible();
	await page.goBack();
	await expect(title(m.page_lights())).toBeVisible();
	await expect(
		page.getByRole('region', { name: m.shared_update_out({ version: '99.0.0' }) })
	).toBeHidden();
});

test('shows what a press found out, though nothing can be read after it', async ({ page }) => {
	await newer(page, 'docker');
	await page.route('**/api/v2/system/update', (route) => route.fulfill({ status: 503, json: {} }));
	await page.goto('/#/about');
	await page.getByRole('button', { name: m.update_check_button() }).click();
	await expect(page.getByRole('status').filter({ hasText: '99.0.0' })).toBeVisible();
});

test.describe('on a phone on its side', () => {
	test.use({ viewport: { width: 640, height: 320 } });
	test('all of the dialog can be reached', async ({ page }) => {
		const change = await newer(page, 'docker');
		const notes = 'Many things are new.\n'.repeat(60);
		change({ latest: { version: '99.0.0', url: 'https://example.org', age_days: 3, notes } });
		await page.goto('/#/');
		await page.getByRole('button', { name: m.shared_whats_new() }).click();
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		const box = (await dialog.boundingBox())!;
		expect(box.y).toBeGreaterThanOrEqual(0);
		expect(box.y + box.height).toBeLessThanOrEqual(320);
		await dialog.getByRole('button', { name: m.update_dialog_copy() }).scrollIntoViewIfNeeded();
		await expect(dialog.getByRole('button', { name: m.update_dialog_copy() })).toBeInViewport();
	});
});

const CHECKING = {
	can_install: false,
	cannot_install_reason: 'LedFx is checking the new version.',
	cannot_install_reason_message: { key: 'update_being_checked', params: {} }
};
const READY = {
	can_install: true,
	cannot_install_reason: null,
	cannot_install_reason_message: null
};
const REFUSED = {
	can_install: false,
	cannot_install_reason: 'LedFx can’t confirm that this version comes from us.',
	cannot_install_reason_message: {
		key: 'update_not_accepted',
		params: { version: RELEASE.version }
	}
};

for (const width of [1440, 390, 320]) {
	for (const wait of [0, 600])
		test(`nothing on About moves in ${width} pixels when an answer takes ${wait} ms`, async ({
			page
		}) => {
			await page.setViewportSize({ width, height: 800 });
			const tell = await noticesOf(page);
			const change = await newer(page, 'windows_setup');
			change({ status: 'not_checked', latest: null });
			await page.route('**/api/v2/system/update/check', async (route) => {
				await new Promise((done) => setTimeout(done, wait));
				await route.fallback();
			});
			await page.goto('/#/about');
			const main = page.getByRole('main');
			const button = (name: string) => main.getByRole('button', { name, exact: true });
			const check = button(m.update_check_button());
			await expect(check).toBeVisible();
			await page.evaluate(() => document.fonts.ready);
			await watchPlaces(page);

			change({ status: 'not_checked', last_check_failed: true });
			await check.click();
			await expect(page.getByText(m.update_check_failed())).toBeVisible();
			change({ status: 'up_to_date', last_check_failed: false });
			await check.click();
			await expect(page.getByText(m.update_check_newest())).toBeVisible();
			await expect(check).toBeEnabled();

			change({ status: 'available', latest: RELEASE, ...CHECKING });
			await check.click();
			await expect(button(m.update_now_button())).toBeDisabled();
			change(READY);
			tell('update', null);
			await expect(button(m.update_now_button())).toBeEnabled();
			change(REFUSED);
			tell('update', null);
			await expect(button(m.update_button_how())).toBeEnabled();
			for (const [status, says] of [
				['offline', m.update_check_offline()],
				['not_a_release', m.update_check_no_release()]
			] as const) {
				change({ status, latest: null });
				tell('update', null);
				await expect(page.getByText(says)).toBeVisible();
			}
			expect(await placesSeen(page)).toHaveLength(1);
		});

	test(`nothing on Lights moves in ${width} pixels when a newer LedFx comes out`, async ({
		page
	}) => {
		await page.setViewportSize({ width, height: 800 });
		const tell = await noticesOf(page);
		const change = await newer(page, 'windows_setup');
		change({ status: 'not_checked', latest: null });
		await page.goto('/#/');
		await expect(page.getByRole('heading', { name: m.page_lights(), level: 1 })).toBeVisible();
		await expect(page.getByRole('main').getByRole('article').first()).toBeVisible();
		await page.evaluate(() => document.fonts.ready);
		await watchPlaces(page);
		// It comes as a message over the page.
		change({ status: 'available', latest: RELEASE, ...CHECKING });
		tell('update', null);
		const box = page.getByRole('region', { name: m.shared_update_out({ version: '99.0.0' }) });
		await expect(page.getByRole('button', { name: m.action_show(), exact: true })).toBeVisible();
		await expect(box).toBeHidden();
		expect(await placesSeen(page)).toHaveLength(1);

		// On the next visit it has its place, which it keeps.
		await page.reload();
		await expect(box).toBeVisible();
		await page.evaluate(() => document.fonts.ready);
		await watchPlaces(page);
		const update = box.getByRole('button', { name: m.update_now_button() });
		await expect(update).toBeDisabled();
		await expect(box).toContainText(CHECKING.cannot_install_reason);
		change(READY);
		tell('update', null);
		await expect(update).toBeEnabled();
		change(REFUSED);
		tell('update', null);
		await expect(box.getByRole('button', { name: m.update_button_how() })).toBeVisible();
		expect(await placesSeen(page)).toHaveLength(1);
	});
}
