import { expect, SHELF, test } from './fixtures/ledfx';
import { faults } from './fixtures/faults';
import { measure } from './fixtures/frame-rate';

// A dummy light has no Wi-Fi: the measurements here are made up.
test('says why a light is slow, once the numbers have said so for a while', async ({ page }) => {
	await measure(page, () => ({
		devices: [
			{
				device_id: 'dev_7h3k9m2qpx',
				name: null,
				firmware_version: null,
				pixel_count: null,
				sent_fps: 61,
				fps: 60,
				signal_percent: 40,
				rssi_dbm: -80
			}
		]
	}));
	await page.goto(`/#/lights/${SHELF}`);
	const rate = page.getByLabel('Frames per second', { exact: true });
	const advice = page.getByRole('status').filter({ hasText: 'Wi-Fi signal' });
	await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
	await expect(advice).toBeHidden();
	await expect(rate).toBeHidden();
	await expect(advice).toContainText('The Wi-Fi signal to this light is weak.', {
		timeout: 10_000
	});
	await expect(rate).toContainText('61 a second');
	await expect(advice.getByRole('link', { name: 'What to do' })).toHaveAttribute(
		'href',
		/docs\.ledfx\.app\/en\/(stable|latest)\/troubleshoot\/network\.html/
	);
	expect(await faults(page)).toEqual([]);
});

test('says that it isn’t the light’s own effect when LedFx is busy with something else', async ({
	page
}) => {
	await measure(page, () => ({ fps: 27, render_ms_average: 0.2, late_ms_average: 20 }));
	await page.goto(`/#/lights/${SHELF}`);
	const advice = page.getByRole('status').filter({ hasText: 'What to do' });
	await expect(advice).toContainText('LedFx gets to it late', { timeout: 10_000 });
	await expect(advice).not.toContainText('too slow for this effect');
	await expect(advice.getByRole('link')).toHaveAttribute('href', /network\.html#busy-with-others$/);
});

test('while all is well the numbers show only for whoever asked for them', async ({ page }) => {
	await measure(page, () => ({}));
	await page.goto(`/#/lights/${SHELF}`);
	const settings = page.getByRole('region', { name: 'Settings' });
	await settings.getByRole('button', { name: 'Advanced' }).click();
	const asked = settings.getByRole('switch', { name: 'Show the frame rate' });
	const rate = page.getByLabel('Frames per second', { exact: true });
	await asked.click();
	await expect(rate).toContainText('61 a second');
	await asked.click();
	await expect(rate).toBeHidden();
});
