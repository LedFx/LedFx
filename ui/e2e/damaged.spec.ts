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
		.filter({ has: page.getByRole('link', { name: m.app_shell_config_error_link() }) });
	await expect(notice).toBeVisible();
	await notice.getByRole('link').click();
	await page.getByLabel(m.config_backup_config_file()).setInputFiles(FIXTURE_CONFIG);
	await page.getByRole('dialog').getByRole('button', { name: m.action_import() }).click();
	await expect(notice).toBeHidden({ timeout: 20_000 });
	await page.getByRole('link', { name: m.page_lights(), exact: true }).click();
	await expect(page.getByRole('link', { name: 'Shelf strip', exact: true })).toBeVisible();
});
