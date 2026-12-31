// A Blender as LedFx 2.2.1 stored it: its effects ran on lights of their own, without LEDs.
import { join } from 'node:path';
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures/ledfx';

test.use({ config: join(import.meta.dirname, 'fixtures/old-blender-config.json') });

const part = (page: Page, name: string) =>
	page
		.getByRole('region', { name: 'Settings' })
		.getByRole('button', { name: new RegExp(`^${name}:`) });

test('an old Blender has its effects after the update, and so do its scenes', async ({ page }) => {
	await page.goto('/#/');
	await page.getByRole('link', { name: 'Wall', exact: true }).click();
	await expect(part(page, 'Mask')).toContainText('Texter');
	await expect(part(page, 'Background')).toContainText('Plasma2d');

	await page.getByRole('link', { name: 'Scenes', exact: true }).click();
	await page.getByRole('button', { name: 'Calm', exact: true }).click();
	await page.getByRole('link', { name: 'Lights', exact: true }).first().click();
	await page.getByRole('link', { name: 'Wall', exact: true }).click();
	await expect(part(page, 'Mask')).toContainText('Gradient');
	await expect(part(page, 'Background')).toContainText('Plasma2d');
});

test('a light that two Blenders shared is in both, and the page says so', async ({ page }) => {
	await page.goto('/#/');
	await expect(page.getByRole('link', { name: 'Shelf', exact: true })).toBeVisible();
	await expect(page.getByRole('link', { name: /^Wall-/ })).toBeHidden();
	await page.getByRole('button', { name: 'See what' }).click();
	const changes = page.getByRole('dialog').getByRole('listitem');
	const itself =
		'has a Blender that used lights without LEDs. Their effects are now part of it, so it may look a little different.';
	await expect(changes).toContainText([`The light “Wall” ${itself}`, `The light “Desk” ${itself}`]);
	await page.keyboard.press('Escape');
	for (const name of ['Wall', 'Desk']) {
		await page.getByRole('link', { name, exact: true }).click();
		await expect(part(page, 'Foreground')).toContainText('Rainbow');
		await page.getByRole('link', { name: 'Lights', exact: true }).first().click();
	}
});
