import { readFileSync } from 'node:fs';
import { expect, test } from './fixtures/ledfx';

test('follow the log, search it and save it', async ({ page, request, context }) => {
	await page.goto('/#/settings');
	await page.getByRole('link', { name: 'Log' }).click();
	const log = page.getByRole('list', { name: 'Log' });
	await expect(log.getByRole('listitem').first()).toBeVisible();

	// Something that LedFx writes down.
	const added = await request.post('/api/devices', {
		data: { type: 'dummy', config: { name: 'Attic lamp', pixel_count: 10 } }
	});
	const { device } = await added.json();
	const line = 'Creating a virtual for device Attic lamp';
	await expect(log.getByText(line)).toBeVisible();

	await page.getByRole('searchbox', { name: 'Search the log' }).fill(line);
	await expect(log.getByRole('listitem')).toHaveCount(1);
	const download = page.waitForEvent('download');
	await page.getByRole('button', { name: 'Save as a file' }).click();
	const saved = readFileSync(await (await download).path(), 'utf8');
	expect(saved).toMatch(
		/^[\d-]+ [\d:]+ INFO ledfx\.virtuals: Creating a virtual for device Attic lamp \(.*\)\n$/
	);
	await page.getByRole('button', { name: 'Problems only' }).click();
	await expect(log.getByText(`No line matches “${line}”.`)).toBeVisible();

	// Another window has it too, and neither stops the other.
	const other = await context.newPage();
	await other.goto('/#/log');
	await expect(other.getByText(line)).toBeVisible();
	const search = page.getByRole('searchbox', { name: /^Search the log/ });
	await log.getByRole('button', { name: 'Show all' }).click();
	await expect(search).toHaveValue('');
	await expect(search).toBeFocused();
	await expect(search).toHaveAttribute('placeholder', /^Search \d+ lines$/);
	await request.delete(`/api/devices/${device.id}`);
	const removed = /removed with device .*Attic lamp/;
	await expect(log.getByText(removed)).toBeVisible();
	await expect(other.getByText(removed)).toBeVisible();
	await other.close();
});
