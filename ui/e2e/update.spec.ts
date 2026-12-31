import { OLD_CONFIG } from '../scripts/ledfx.ts';
import { faults } from './fixtures/faults';
import { expect, read, test } from './fixtures/ledfx';
import { m } from '../src/lib/paraglide/messages.js';

test.use({ config: OLD_CONFIG });

test('an old setup is all there after the update, which says what it changed', async ({
	page,
	request
}) => {
	// The step that gives everything a random id is in LedFx, but not in use yet.
	const lights: { id: string }[] = await read(request, '/api/v2/virtuals');
	const isFromName = lights.some(({ id }) => id === 'shelf-strip');
	test.skip(isFromName, 'this LedFx still makes ids from names');

	await page.goto('/#/');
	for (const name of ['Shelf strip', 'Desk', 'Whole room']) {
		await expect(page.getByRole('link', { name, exact: true })).toBeVisible();
	}
	await page.getByRole('button', { name: m.update_notice_see() }).click();
	const dialog = page.getByRole('dialog', { name: m.update_notice_title() });
	const thing = (kind: string, name: string) => m.update_report_thing({ kind, name });
	const [room, film] = [thing('virtual', 'Whole room'), thing('scene', 'Film night')];
	const [evening, stage] = [thing('playlist', 'Evening'), thing('pad_set', 'Stage')];
	const findings = [
		m.update_report_renamed({ kind: 'scene', from: 'Party', to: 'Party (2)' }),
		m.update_report_uses_missing({ subject: room, missing: 'device' }),
		m.update_report_song_moments(),
		m.update_report_used_missing({ subject: film, missing: 'virtual' }),
		m.update_report_used_missing({ subject: evening, missing: 'scene' }),
		m.update_report_used_missing({ subject: stage, missing: 'virtual' }),
		m.update_report_dark_when_a_light_stops()
	];
	await expect(dialog.getByRole('listitem')).toHaveCount(findings.length);
	await expect(dialog.getByRole('listitem')).toContainText(findings);

	const guide = dialog.locator('a[href*="coming_from_ledfx_2"]');
	await expect(guide).toHaveAttribute('href', /\/guide\/coming_from_ledfx_2\.html$/);
	expect(await faults(page)).toEqual([]);

	await dialog.getByRole('link', { name: m.update_report_open_moments() }).click();
	await expect(dialog).toBeHidden();
	await expect(page.getByText('Song One')).toBeVisible();
	await page.getByRole('button', { name: m.update_notice_see() }).click();
	await dialog.getByRole('link', { name: m.update_report_open_settings() }).click();
	await expect(dialog).toBeHidden();
	await expect(
		page.getByRole('heading', { name: m.shared_light_settings(), level: 1 })
	).toBeVisible();
	await expect(page.getByRole('link', { name: 'Whole room' })).toBeVisible();

	// Until someone says so, it stays.
	await page.reload();
	await page.getByRole('button', { name: m.update_notice_see() }).click();
	await dialog.getByRole('button', { name: m.update_notice_dismiss() }).click();
	await expect(dialog).toBeHidden();
	await expect(page.getByRole('button', { name: m.update_notice_see() })).toBeHidden();
	await page.goto('/#/');
	await page.reload();
	await expect(page.getByRole('link', { name: 'Desk', exact: true })).toBeVisible();
	await expect(page.getByRole('button', { name: m.update_notice_see() })).toBeHidden();
});

test('a part on a device that is gone stays dark, and can be removed', async ({ page }) => {
	await page.goto('/#/');
	await page.getByRole('link', { name: 'Whole room', exact: true }).click();
	await expect(
		page.getByText(
			m.light_page_pixels_on({
				count: 118,
				devices: `Shelf strip, Desk, ${m.light_page_missing()}`
			})
		)
	).toBeVisible();
	await page.getByRole('link', { name: m.shared_light_settings() }).click();
	const pixels = page.getByRole('form', { name: m.light_parts_label() });
	const save = pixels.getByRole('button', { name: m.action_save() });
	const part = (number: number) => m.light_parts_part({ number });
	const dark = m.light_part_missing({ count: 10 });
	await expect(pixels.getByRole('listitem', { name: part(3) })).toContainText(dark);

	// Moved, it is still the same part to LedFx.
	await pixels.getByRole('button', { name: m.light_part_row_up({ name: part(3) }) }).click();
	await save.click();
	await expect(save).toBeDisabled();
	await expect(pixels.getByRole('listitem', { name: part(2) })).toContainText(dark);
	await pixels.getByRole('button', { name: m.light_part_row_down({ name: part(2) }) }).click();
	await pixels.getByRole('button', { name: m.action_remove_name({ name: part(3) }) }).click();
	await save.click();
	await expect(save).toBeDisabled();
	await page.getByRole('link', { name: 'Whole room' }).click();
	await expect(
		page.getByText(m.light_page_pixels_on({ count: 108, devices: 'Shelf strip, Desk' }), {
			exact: true
		})
	).toBeVisible();
});
