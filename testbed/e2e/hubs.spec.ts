import type { Page } from '@playwright/test';
import { COLOUR, expect, type LedFx, test, keyboard } from './fixtures.ts';

/** The light of the only device behind the only hub. */
async function onlyLight(ledfx: LedFx): Promise<string> {
	const [device] = await ledfx.call('GET', '/api/v2/devices');
	return device.own_virtual_id;
}
const dialog = (page: Page) => page.getByRole('dialog');

test('a Hue bridge is found, paired by its button, and shows colours; it is paired again when it forgot LedFx', async ({
	page,
	ledfx,
	wall
}) => {
	test.setTimeout(240_000);
	await wall.bridge('locked');
	try {
		await page.goto('/#/devices');
		// LedFx searches some seconds after its start, and hears what announces itself.
		await page.getByRole('button', { name: 'Set up Wall Hue' }).click({ timeout: 60_000 });
		await expect(dialog(page).getByRole('status')).toContainText(/button/i);
		await wall.bridge('press');
		await expect(page.getByRole('heading', { name: 'Wall Hue', level: 1 })).toBeVisible();
		await expect(page.getByRole('list', { name: 'Found' })).toContainText('3 lights');
		await page.getByRole('button', { name: 'Add Testbed' }).click();
		await expect(page.getByRole('link', { name: 'Added. Open Testbed' })).toBeVisible();
		const light = await onlyLight(ledfx);
		await ledfx.setEffect(light, 'single_color', { ...COLOUR, color: '#00ff00' });
		await wall.becomes('hue', 3, '#00ff00');

		await wall.bridge('locked'); // the press from before counts no more
		await wall.bridge('forget');
		// LedFx asks a hub once a minute.
		await page.getByRole('button', { name: 'Pair again' }).click({ timeout: 90_000 });
		await expect(dialog(page).getByRole('status')).toContainText(/button/i);
		await wall.bridge('press');
		await expect(dialog(page)).toBeHidden();
		await expect(page.getByRole('list', { name: 'Found' })).toContainText('Testbed');
		await ledfx.setEffect(light, 'single_color', { ...COLOUR, color: '#0000ff' });
		await wall.becomes('hue', 3, '#0000ff');

		await ledfx.addScene('Evening', light, '#0000ff');
		await page.getByRole('button', { name: 'More for “Wall Hue”' }).click();
		await page.getByRole('menuitem', { name: 'Remove…' }).click();
		await expect(dialog(page)).toContainText('Testbed');
		await expect(dialog(page)).toContainText('Evening');
		await dialog(page).getByRole('button', { name: 'Remove' }).click();
		await expect(dialog(page)).toBeHidden();
		await expect.poll(() => ledfx.call('GET', '/api/v2/hubs')).toEqual([]);
		expect(await ledfx.call('GET', '/api/v2/devices')).toEqual([]);
		await wall.goesSilent('hue');
	} finally {
		await wall.bridge('open');
	}
});

test('a cancelled pairing lets nobody in, though the button is pressed later', async ({
	page,
	ledfx,
	wall
}) => {
	await wall.bridge('locked');
	try {
		await page.goto('/#/add-device/hue');
		await page.getByRole('textbox', { name: 'Address' }).fill('wall');
		await page.getByRole('button', { name: 'Add', exact: true }).click();
		await expect(dialog(page).getByRole('status')).toContainText(/button/i);
		await dialog(page).getByRole('button', { name: 'Cancel' }).click();
		await expect(dialog(page)).toBeHidden();
		await wall.bridge('press');
		await page.waitForTimeout(4000); // more than LedFx waits between two tries
		expect(await ledfx.call('GET', '/api/v2/hubs')).toEqual([]);
	} finally {
		await wall.bridge('open');
	}
});

test('an OpenRGB server is added by its name, and its keyboard shows the colour', async ({
	page,
	ledfx
}) => {
	await page.goto('/#/add-device/openrgb');
	await page.getByRole('textbox', { name: 'Address' }).fill('openrgb');
	await page.getByRole('button', { name: 'Add', exact: true }).click();
	await expect(page.getByRole('list', { name: 'Found' })).toContainText(
		`${keyboard().length} LEDs`
	);
	await page.getByRole('button', { name: 'Add Keyboard' }).click();
	await expect(page.getByRole('link', { name: 'Added. Open Keyboard' })).toBeVisible();
	const light = await onlyLight(ledfx);
	for (const color of ['#ff0000', '#0000ff']) {
		await ledfx.setEffect(light, 'single_color', { ...COLOUR, color });
		await expect.poll(() => [...new Set(keyboard())]).toEqual([color]);
	}
});
