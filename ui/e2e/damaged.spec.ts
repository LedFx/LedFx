import { join } from 'node:path';
import { FIXTURE_CONFIG } from '../scripts/ledfx.ts';
import { expect, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

test.use({ config: join(import.meta.dirname, 'fixtures/damaged-config.json') });

test('a LedFx that can’t read its config says so, and an import brings everything back', async ({
	page
}) => {
	await page.goto('/#/');
	const notice = page
		.getByRole('status')
		.filter({ hasText: m.app_shell_config_error({ reason: '' }) });
	await expect(notice).toBeVisible();
	await notice.getByRole('link').click();
	await page.getByLabel('Config file').setInputFiles(FIXTURE_CONFIG);
	await page.getByRole('dialog').getByRole('button', { name: 'Import' }).click();
	await expect(notice).toBeHidden({ timeout: 20_000 });
	await page.getByRole('link', { name: 'Lights', exact: true }).click();
	await expect(page.getByRole('link', { name: 'Shelf strip', exact: true })).toBeVisible();
});
