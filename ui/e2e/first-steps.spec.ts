import { join } from 'node:path';
import { playBeat } from '../scripts/sound.ts';
import { expect, read, test } from './fixtures/ledfx';

test.use({ config: join(import.meta.dirname, 'fixtures/empty-config.json') });

test('closed first steps stay closed, and a new LedFx says what needs a light', async ({
	page
}) => {
	await page.goto('/#/');
	const steps = page.getByRole('region', { name: 'First steps' });
	await expect(steps).toBeVisible();
	await expect(page.getByRole('heading', { name: 'No lights yet' })).toBeHidden();
	await steps.getByRole('button', { name: 'Close the first steps' }).click();
	await expect(steps).toBeHidden();
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
	await page.reload();
	await expect(page.getByRole('heading', { name: 'No lights yet' })).toBeVisible();
	await expect(steps).toBeHidden();

	await page.getByRole('link', { name: 'Explore' }).click();
	await expect(page.getByRole('heading', { name: 'Effects' })).toBeVisible();
	await expect(page.getByRole('link', { name: 'Effects', exact: true })).toBeHidden();
	await expect(page.getByText('Most of this needs a light first.')).toBeVisible();
	await page.getByRole('link', { name: 'Add a device' }).click();
	await expect(page.getByRole('heading', { name: 'Add a device', level: 1 })).toBeVisible();
});

test('without a sound input the steps go on, and once done they stay away', async ({
	page,
	request
}) => {
	const added = { type: 'dummy', config: { name: 'Shelf', pixel_count: 30 } };
	const device = await (await request.post('/api/v2/devices', { data: added })).json();
	await page.goto('/#/');
	const steps = page.getByRole('region', { name: 'First steps' });
	await expect(steps.getByRole('link', { name: 'Choose an input' })).toBeVisible();
	await expect(steps.getByRole('button', { name: 'Save a scene' })).toBeHidden();
	await steps.getByRole('link', { name: 'Show the effects' }).click();
	await page.getByRole('button', { name: /^Rainbow/ }).click();
	await expect(page.getByRole('region', { name: 'Presets' })).toBeVisible();
	await page.getByRole('navigation').getByRole('link', { name: 'Lights' }).click();
	await steps.getByRole('button', { name: 'Save a scene' }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('textbox', { name: 'Name' }).fill('Evening');
	await dialog.getByRole('button', { name: 'Save' }).click();
	await expect(steps).toBeHidden();

	const [scene] = await read(request, '/api/v2/scenes');
	await request.delete(`/api/v2/scenes/${scene.id}`);
	await request.delete(`/api/v2/devices/${device.id}`);
	await expect(page.getByRole('heading', { name: 'No lights yet' })).toBeVisible();
	await expect(steps).toBeHidden();
});

test('the first steps tick themselves off as they are done', async ({ page, ledfx }) => {
	await page.goto('/#/');
	const steps = page.getByRole('region', { name: 'First steps' });
	const items = steps.getByRole('listitem');
	const done = (count: number) => expect(items.filter({ hasText: '(done)' })).toHaveCount(count);
	const back = () => page.getByRole('navigation').getByRole('link', { name: 'Lights' }).click();
	await expect(items).toHaveCount(4);
	await done(0);
	await steps.getByRole('link', { name: 'Explore' }).click();
	await expect(page.getByRole('heading', { name: 'Explore', level: 1 })).toBeVisible();
	await back();

	await steps.getByRole('link', { name: 'Add a device' }).click();
	await page.getByRole('link', { name: /^Dummy/ }).click();
	await page.getByRole('textbox', { name: 'Name' }).fill('Shelf');
	await page.getByRole('button', { name: 'Add device' }).click();
	await expect(page.getByRole('heading', { name: 'Shelf', level: 1 })).toBeVisible();
	await back();
	await done(1);

	// LedFx hears nothing without a sound card: a browser's sound is one.
	const beat = await playBeat(ledfx.url, 'Kitchen radio');
	await steps.getByRole('link', { name: 'Choose an input' }).click();
	// LedFx sends no notice about a browser's sound that starts, so the page reads again.
	await page.reload();
	await page.getByRole('radio', { name: /Kitchen radio/ }).check();
	await back();
	await done(2);

	await steps.getByRole('link', { name: 'Show the effects' }).click();
	await page.getByRole('button', { name: /^Rainbow/ }).click();
	await expect(page.getByRole('region', { name: 'Presets' })).toBeVisible();
	await back();
	await done(3);

	await steps.getByRole('button', { name: 'Save a scene' }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByRole('textbox', { name: 'Name' }).fill('Evening');
	await dialog.getByRole('button', { name: 'Save' }).click();
	await expect(steps).toBeHidden();
	await expect(page.getByRole('heading', { level: 1 })).toBeFocused();
	beat.stop();
});
