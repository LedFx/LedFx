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
	await page.getByRole('button', { name: 'See what' }).click();
	const dialog = page.getByRole('dialog', { name: 'What the update changed' });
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

	const guide = dialog.getByRole('link', { name: 'what the new page doesn’t have' });
	await expect(guide).toHaveAttribute('href', /\/guide\/coming_from_ledfx_2\.html$/);
	expect(await faults(page)).toEqual([]);

	await dialog.getByRole('link', { name: 'See these moments' }).click();
	await expect(dialog).toBeHidden();
	await expect(page.getByText('Song One')).toBeVisible();
	await page.getByRole('button', { name: 'See what' }).click();
	await dialog.getByRole('link', { name: 'Open its settings' }).click();
	await expect(dialog).toBeHidden();
	await expect(page.getByRole('heading', { name: 'Light settings', level: 1 })).toBeVisible();
	await expect(page.getByRole('link', { name: 'Whole room' })).toBeVisible();

	// Until someone says so, it stays.
	await page.reload();
	await page.getByRole('button', { name: 'See what' }).click();
	await dialog.getByRole('button', { name: 'Don’t show again' }).click();
	await expect(dialog).toBeHidden();
	await expect(page.getByRole('button', { name: 'See what' })).toBeHidden();
	await page.goto('/#/');
	await page.reload();
	await expect(page.getByRole('link', { name: 'Desk', exact: true })).toBeVisible();
	await expect(page.getByRole('button', { name: 'See what' })).toBeHidden();
});

test('a part on a device that is gone stays dark, and can be removed', async ({ page }) => {
	await page.goto('/#/');
	await page.getByRole('link', { name: 'Whole room', exact: true }).click();
	await expect(page.getByText('118 LEDs on Shelf strip, Desk, a missing device')).toBeVisible();
	await page.getByRole('link', { name: 'Light settings' }).click();
	const pixels = page.getByRole('form', { name: 'LEDs' });
	const save = pixels.getByRole('button', { name: 'Save' });
	const dark = 'LedFx doesn’t have this device. Its 10 LEDs stay dark';
	await expect(pixels.getByRole('listitem', { name: 'Part 3' })).toContainText(dark);

	// Moved, it is still the same part to LedFx.
	await pixels.getByRole('button', { name: 'Move “Part 3” up' }).click();
	await save.click();
	await expect(save).toBeDisabled();
	await expect(pixels.getByRole('listitem', { name: 'Part 2' })).toContainText(dark);
	await pixels.getByRole('button', { name: 'Move “Part 2” down' }).click();
	await pixels.getByRole('button', { name: 'Remove “Part 3”' }).click();
	await save.click();
	await expect(save).toBeDisabled();
	await page.getByRole('link', { name: 'Whole room' }).click();
	await expect(page.getByText('108 LEDs on Shelf strip, Desk', { exact: true })).toBeVisible();
});
