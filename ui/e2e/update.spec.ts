import { OLD_CONFIG } from '../scripts/ledfx.ts';
import { faults } from './fixtures/faults';
import { expect, read, test } from './fixtures/ledfx';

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
	await expect(dialog.getByRole('listitem')).toHaveText([
		'The scene “Party” is now called “Party (2)”.',
		/^The light “Whole room” uses a device that doesn’t exist\. +Open its settings$/,
		/^Scenes that you once chose for moments of songs can start again, .* See these moments$/,
		'The scene “Film night” used a light that doesn’t exist. LedFx took it out.',
		'The playlist “Evening” used a scene that doesn’t exist. LedFx took it out.',
		'The set of pads “Stage” used a light that doesn’t exist. LedFx took it out.',
		/^A light that stops goes black now: “Dark when a light stops” is on/
	]);

	const guide = dialog.getByRole('link', { name: 'what the new page doesn’t have' });
	await expect(guide).toHaveAttribute('href', /\/guide\/page_of_ledfx_2\.html$/);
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
