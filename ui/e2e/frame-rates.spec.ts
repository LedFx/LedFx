// Frame rates that an older LedFx saved: 100 and 62, which this one doesn't draw.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import type { Page } from '@playwright/test';
import type { Running } from '../scripts/ledfx.ts';
import { faults } from './fixtures/faults';
import { expect, test } from './fixtures/ledfx';
import { wider } from './fixtures/pages';
import { m } from '../src/lib/paraglide/messages.js';
import { ledfxTexts } from './fixtures/names';

test.use({ config: join(import.meta.dirname, 'fixtures/old-rates-config.json') });

const SHELF = 'dev_7h3k9m2qpx';
const DESK = 'dev_2c8wzt5v0n';
const RATES = ['10', '12', '15', '20', '24', '30', '40', '60', '120'];

/** The rate of a device in the config file. */
function saved({ configDir }: Running, id: string): unknown {
	const { devices } = JSON.parse(readFileSync(join(configDir, 'config.json'), 'utf8'));
	return devices.find((device: { id: string }) => device.id === id).config;
}
async function openRate(page: Page, address: string) {
	await page.goto(`/#/${address}`);
	await page.getByRole('button', { name: m.schema_form_advanced() }).click();
	return page.locator('[data-field="refresh_rate"]').getByRole('combobox');
}
/** What the page sends to change a device. */
function changesOf(page: Page) {
	const sent: unknown[] = [];
	page.on('request', (request) => {
		if (request.method() === 'PATCH') sent.push(request.postDataJSON());
	});
	return sent;
}

for (const [name, id, rate] of [
	['Shelf', SHELF, 100],
	['Desk', DESK, 62]
] as const) {
	test(`a saved ${rate} shows as 60, and stays until another one is chosen`, async ({
		page,
		ledfx
	}) => {
		const sent = changesOf(page);
		const choice = await openRate(page, `devices/${id}`);
		await expect(choice).toHaveText('60');
		const field = page.locator('[data-field=refresh_rate]');
		await expect(
			field.getByRole('button', {
				name: m.field_row_reset({ label: ledfxTexts.schemas_refresh_rate_title })
			})
		).toBeHidden();
		await expect(page.getByText(m.device_frame_rate({ count: 60 }))).toBeHidden();
		await choice.click();
		await expect(page.getByRole('option')).toHaveText(
			RATES.map((each) => new RegExp(`^\\s*${each}\\b`))
		);
		await page.getByRole('option', { name: '30', exact: true }).click();
		await choice.click();
		await page.getByRole('option', { name: '60', exact: true }).click();
		await expect(page.getByRole('button', { name: m.action_save() })).toBeDisabled();

		const box = page.locator('[data-field="name"]').getByRole('textbox');
		await box.fill(`${name} 2`);
		await page.getByRole('button', { name: m.action_save() }).click();
		await expect(page.getByText(m.shared_saved(), { exact: true })).toBeVisible();
		expect(sent).toEqual([{ config: { name: `${name} 2` } }]);
		await expect
			.poll(() => saved(ledfx, id))
			.toMatchObject({ name: `${name} 2`, refresh_rate: rate });

		await choice.click();
		await page.getByRole('option', { name: '30', exact: true }).click();
		await page.getByRole('button', { name: m.action_save() }).click();
		await expect.poll(() => saved(ledfx, id)).toMatchObject({ refresh_rate: 30 });
		await expect(choice).toHaveText('30');
	});
}

test('a new device has 60', async ({ page }) => {
	const choice = await openRate(page, 'add-device/dummy');
	await expect(choice).toHaveText('60');
});

test('says so when the light itself can show fewer', async ({ page }) => {
	await page.route('**/api/v2/devices', async (route) => {
		const response = await route.fetch();
		const devices = await response.json();
		await route.fulfill({
			response,
			json: devices.map((device: object) => ({ ...device, frame_rate: 24 }))
		});
	});
	const choice = await openRate(page, `devices/${SHELF}`);
	const line = page.getByRole('form').getByText(/\b24\b/);
	await expect(line).toBeVisible();
	// It is about what is saved.
	await choice.click();
	await page.getByRole('option', { name: '40', exact: true }).click();
	await expect(line).toBeHidden();
});

test('the choice is in order for a screen reader, and fits a phone', async ({ page }) => {
	await page.setViewportSize({ width: 320, height: 640 });
	const choice = await openRate(page, `devices/${DESK}`);
	expect(await wider(page)).toBe(0);
	await choice.click();
	const longest = page.getByRole('option', { name: /^120/ });
	await expect(longest).toContainText(ledfxTexts.schemas_refresh_rate_choice_help_120);
	await expect(longest).toBeInViewport({ ratio: 1 });
	// What opens over a page is in no landmark, wherever it is.
	const found = await faults(page);
	expect(found.filter((fault) => !fault.startsWith('region:'))).toEqual([]);
});
