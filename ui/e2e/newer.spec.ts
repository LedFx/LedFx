import { pasted } from './fixtures/clipboard';
import { faults } from './fixtures/faults';
import { expect, test } from './fixtures/ledfx';
import { noticesOf } from './fixtures/searches';
import { newer, type Updates } from './fixtures/newer';

test('tells of a newer LedFx once, and what is new in it', async ({ page }) => {
	const change = await newer(page, 'windows_zip');
	await page.goto('/#/');
	const box = page.getByRole('region', { name: 'LedFx 99.0.0 is out' });
	await expect(box).toContainText('You have 3.0.0.');
	expect(await faults(page)).toEqual([]);
	await box.getByRole('button', { name: 'What’s new' }).click();
	const dialog = page.getByRole('dialog', { name: 'LedFx 99.0.0' });
	// As it is written: nothing in it is taken for HTML.
	await expect(dialog.getByRole('region', { name: 'What’s new' })).toHaveText(
		'- Faster - <b>Bolder</b>'
	);
	for (const name of ['All that is new', 'Go to the download'])
		await expect(dialog.getByRole('link', { name })).toHaveAttribute('href', /tag\/v99\.0\.0$/);
	expect(await faults(page)).toEqual([]);
	await page.keyboard.press('Escape');

	await box.getByRole('button', { name: 'Close until the next version' }).click();
	await expect(box).toBeHidden();
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
	await page.reload();
	const about = page.getByRole('link', { name: '99.0.0 is out' });
	await expect(about).toBeVisible();
	await expect(box).toBeHidden();
	await about.click();
	await expect(page.getByRole('button', { name: 'What’s new' })).toBeVisible();

	change({ last_check_failed: true });
	await page.getByRole('button', { name: 'Check for updates' }).click();
	const said = page.getByRole('status').filter({ hasText: 'reach GitHub' });
	await expect(said).toContainText('LedFx 99.0.0 is out');

	const url = 'javascript:alert(1)';
	change({ last_check_failed: false, latest: { version: '99.1.0', url, age_days: 0, notes: '' } });
	await page.getByRole('button', { name: 'Check for updates' }).click();
	await expect(page.getByRole('status').filter({ hasText: '99.1.0' })).toBeVisible();
	await page.getByRole('button', { name: 'What’s new' }).click();
	await expect(page.getByRole('dialog', { name: 'LedFx 99.1.0' })).toBeVisible();
	await expect(page.getByRole('dialog').getByRole('link')).toHaveCount(0);
	await page.keyboard.press('Escape');
	await page.getByRole('link', { name: 'Lights', exact: true }).click();
	await expect(page.getByRole('region', { name: 'LedFx 99.1.0 is out' })).toBeVisible();
});

const COMMANDS: [Updates['installation'], string][] = [
	['docker', 'docker compose pull\ndocker compose up -d'],
	['uv_tool', 'uv tool upgrade ledfx']
];
for (const [installation, command] of COMMANDS)
	test(`gives the command to copy for ${installation}`, async ({ page }) => {
		await newer(page, installation);
		await page.goto('/#/');
		await page.getByRole('button', { name: 'What’s new' }).click();
		await page.getByRole('button', { name: 'Copy the command' }).click();
		await expect(page.getByText('Copied', { exact: true })).toBeVisible();
		await page.keyboard.press('Escape');
		expect((await pasted(page)).trim()).toBe(command);
	});

test('leads to the guide where LedFx came with pip', async ({ page }) => {
	await newer(page, 'python_package');
	await page.goto('/#/');
	await page.getByRole('button', { name: 'What’s new' }).click();
	const guide = page.getByRole('dialog').getByRole('link', { name: 'How to install LedFx' });
	await expect(guide).toHaveAttribute('href', /installing\.html$/);
});

test('leaves the telling to Home Assistant, but says it on About', async ({ page }) => {
	await newer(page, 'home_assistant');
	await page.goto('/#/about');
	await page.getByRole('button', { name: 'What’s new' }).click();
	await expect(page.getByRole('dialog')).toContainText('Update LedFx in Home Assistant');
	await page.keyboard.press('Escape');
	await expect(page.getByRole('link', { name: '99.0.0 is out' })).toBeHidden();
	await page.getByRole('link', { name: 'Lights', exact: true }).click();
	await expect(page.getByRole('heading', { name: 'Lights', level: 1 })).toBeVisible();
	await expect(page.getByText('99.0.0')).toBeHidden();
});

test('the dialog does not open again by itself, once there was nothing to show', async ({
	page
}) => {
	const tell = await noticesOf(page);
	const change = await newer(page, 'docker');
	await page.goto('/#/');
	const whatsNew = page.getByRole('button', { name: 'What’s new' });
	await whatsNew.click();
	const dialog = page.getByRole('dialog');
	await expect(dialog).toBeVisible();
	change({ status: 'not_checked' }); // as after a restart, until LedFx has asked GitHub
	tell('update', null);
	await expect(dialog).toBeHidden();
	change({ status: 'available' });
	tell('update', null);
	await page.getByRole('button', { name: 'Show', exact: true }).click();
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
	await expect(title('Lights')).toBeVisible();
	change({ status: 'available' });
	tell('update', null);
	const message = page.getByRole('listitem').filter({ hasText: 'LedFx 99.0.0 is out' });
	await message.getByRole('button', { name: 'Close' }).click();
	await expect(message).toBeHidden();
	await page.getByRole('link', { name: 'Scenes' }).first().click();
	await expect(title('Scenes')).toBeVisible();
	await page.goBack();
	await expect(title('Lights')).toBeVisible();
	await expect(page.getByRole('region', { name: 'LedFx 99.0.0 is out' })).toBeHidden();
});

test('shows what a press found out, though nothing can be read after it', async ({ page }) => {
	await newer(page, 'docker');
	await page.route('**/api/v2/system/update', (route) => route.fulfill({ status: 503, json: {} }));
	await page.goto('/#/about');
	await page.getByRole('button', { name: 'Check for updates' }).click();
	await expect(page.getByRole('status').filter({ hasText: 'LedFx 99.0.0 is out' })).toBeVisible();
});

test.describe('on a phone on its side', () => {
	test.use({ viewport: { width: 640, height: 320 } });
	test('all of the dialog can be reached', async ({ page }) => {
		const change = await newer(page, 'docker');
		const notes = 'Many things are new.\n'.repeat(60);
		change({ latest: { version: '99.0.0', url: 'https://example.org', age_days: 3, notes } });
		await page.goto('/#/');
		await page.getByRole('button', { name: 'What’s new' }).click();
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		const box = (await dialog.boundingBox())!;
		expect(box.y).toBeGreaterThanOrEqual(0);
		expect(box.y + box.height).toBeLessThanOrEqual(320);
		await dialog.getByRole('button', { name: /^Copy/ }).scrollIntoViewIfNeeded();
		await expect(dialog.getByRole('button', { name: /^Copy/ })).toBeInViewport();
	});
});
