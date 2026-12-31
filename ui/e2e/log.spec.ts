import { readFileSync } from 'node:fs';
import type { Locator, Page } from '@playwright/test';
import { expect, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

test('follow the log, search it and save it', async ({ page, request, context }) => {
	await page.goto('/#/settings');
	await page.getByRole('link', { name: m.page_log() }).click();
	const log = page.getByRole('list', { name: m.page_log() });
	await expect(log.getByRole('listitem').first()).toBeVisible();

	// Something that LedFx writes down.
	const added = await request.post('/api/devices', {
		data: { type: 'dummy', config: { name: 'Attic lamp', pixel_count: 10 } }
	});
	const { device } = await added.json();
	const name = 'Attic lamp';
	const lines = (of: Locator | Page) => of.getByRole('listitem').filter({ hasText: name });
	await expect(lines(log).first()).toBeVisible();

	await page.getByRole('searchbox', { name: m.log_search() }).fill(name);
	const shown = await lines(log).count();
	await expect(log.getByRole('listitem')).toHaveCount(shown);
	const download = page.waitForEvent('download');
	await page.getByRole('button', { name: m.log_save() }).click();
	const saved = readFileSync(await (await download).path(), 'utf8');
	expect(saved).toMatch(/\n$/);
	const rows = saved.trimEnd().split('\n');
	expect(rows).toHaveLength(shown);
	for (const line of rows) {
		expect(line).toMatch(/^[\d-]+ [\d:]+ [A-Z]+ ledfx[\w.]*: /);
		expect(line).toContain(name);
	}
	await page.getByRole('button', { name: m.log_problems() }).click();
	await expect(log.getByText(m.log_no_match({ search: name }))).toBeVisible();

	// Another window has it too, and neither stops the other.
	const other = await context.newPage();
	await other.goto('/#/log');
	await expect(lines(other).first()).toBeVisible();
	const search = page.getByRole('searchbox', { name: m.log_search() });
	await log.getByRole('button', { name: m.action_show_all() }).click();
	await expect(search).toHaveValue('');
	await expect(search).toBeFocused();
	const before = await lines(log).count();
	await request.delete(`/api/devices/${device.id}`);
	for (const each of [log, other])
		await expect.poll(() => lines(each).count()).toBeGreaterThan(before);
	await other.close();
});
