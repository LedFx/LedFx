// A Blender as LedFx 2.2.1 stored it: its effects ran on lights of their own, without LEDs.
import { join } from 'node:path';
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';
import { typeName } from './fixtures/names';

test.use({ config: join(import.meta.dirname, 'fixtures/old-blender-config.json') });

const part = (page: Page, name: string) =>
	page.getByRole('region', { name: m.light_page_settings() }).locator(`[data-part="${name}"]`);

test('an old Blender has its effects after the update, and so do its scenes', async ({ page }) => {
	await page.goto('/#/');
	await page.getByRole('link', { name: 'Wall', exact: true }).click();
	await expect(part(page, 'mask')).toContainText(typeName('effect', 'texter2d'));
	await expect(part(page, 'background')).toContainText(typeName('effect', 'plasma2d'));

	await page.getByRole('link', { name: m.page_scenes(), exact: true }).click();
	await page.getByRole('button', { name: 'Calm', exact: true }).click();
	await page.getByRole('link', { name: m.page_lights(), exact: true }).first().click();
	await page.getByRole('link', { name: 'Wall', exact: true }).click();
	await expect(part(page, 'mask')).toContainText(typeName('effect', 'gradient'));
	await expect(part(page, 'background')).toContainText(typeName('effect', 'plasma2d'));
});

test('a light that two Blenders shared is in both, and the page says so', async ({ page }) => {
	await page.goto('/#/');
	await expect(page.getByRole('link', { name: 'Shelf', exact: true })).toBeVisible();
	await expect(page.getByRole('link', { name: /^Wall-/ })).toBeHidden();
	await page.getByRole('button', { name: m.update_notice_see() }).click();
	const changes = page.getByRole('dialog').getByRole('listitem');
	await expect(changes).toContainText(
		['Wall', 'Desk'].map((name) =>
			m.update_report_blender({ subject: m.update_report_thing({ kind: 'virtual', name }) })
		)
	);
	await page.keyboard.press('Escape');
	for (const name of ['Wall', 'Desk']) {
		await page.getByRole('link', { name, exact: true }).click();
		await expect(part(page, 'foreground')).toContainText(typeName('effect', 'rainbow'));
		await page.getByRole('link', { name: m.page_lights(), exact: true }).first().click();
	}
});
