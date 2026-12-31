import type { Page } from '@playwright/test';
import { COLOR, expect, type LedFx, test, keyboard } from './fixtures.ts';
import { say } from './texts.ts';

/** The light of the only device behind the only hub. */
async function onlyLight(ledfx: LedFx): Promise<string> {
	const [device] = await ledfx.call('GET', '/api/v2/devices');
	return device.own_virtual_id;
}
const dialog = (page: Page) => page.getByRole('dialog');
/** The hub has been asked, and somebody has to press its button now. */
async function toldWhatToDo(page: Page) {
	const status = dialog(page).getByRole('status');
	// Both of one text: it is empty again when the pairing fails.
	const isTold = async () => {
		const text = (await status.innerText()).trim();
		return text !== '' && text !== say('pair_asking');
	};
	await expect.poll(isTold).toBe(true);
}

test('a Hue bridge is found, paired by its button, and shows colors; it is paired again when it forgot LedFx', async ({
	page,
	ledfx,
	wall
}) => {
	test.setTimeout(240_000);
	await wall.bridge('locked');
	try {
		await page.goto('/#/devices');
		// LedFx searches some seconds after its start, and hears what announces itself.
		await page
			.getByRole('button', { name: `${say('found_list_set_up')} Wall Hue` })
			.click({ timeout: 60_000 });
		await toldWhatToDo(page);
		await wall.bridge('press');
		await expect(page.getByRole('heading', { name: 'Wall Hue', level: 1 })).toBeVisible();
		await expect(page.getByRole('list', { name: say('find_panel_found') })).toContainText(/\b3\b/);
		await page.getByRole('button', { name: `${say('action_add')} Testbed` }).click();
		await expect(
			page.getByRole('link', { name: `${say('found_row_open')} Testbed` })
		).toBeVisible();
		const light = await onlyLight(ledfx);
		await ledfx.setEffect(light, 'single_color', { ...COLOR, color: '#00ff00' });
		await wall.becomes('hue', 3, '#00ff00');

		await wall.bridge('locked'); // the press from before counts no more
		await wall.bridge('forget');
		// LedFx asks a hub once a minute.
		await page
			.getByRole('button', { name: say('action_show'), exact: true })
			.click({ timeout: 90_000 });
		await page.getByRole('button', { name: say('hub_pair_again') }).click();
		await toldWhatToDo(page);
		await wall.bridge('press');
		await expect(dialog(page)).toBeHidden();
		await expect(page.getByRole('list', { name: say('find_panel_found') })).toContainText(
			'Testbed'
		);
		await ledfx.setEffect(light, 'single_color', { ...COLOR, color: '#0000ff' });
		await wall.becomes('hue', 3, '#0000ff');

		await ledfx.addScene('Evening', light, '#0000ff');
		await page.getByRole('button', { name: say('shared_more_for', { name: 'Wall Hue' }) }).click();
		await page.getByRole('menuitem', { name: say('action_remove_more') }).click();
		await expect(dialog(page)).toContainText('Testbed');
		await expect(dialog(page)).toContainText('Evening');
		await dialog(page)
			.getByRole('button', { name: say('action_remove') })
			.click();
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
		await page.locator('[data-field="address"]').getByRole('textbox').fill('wall');
		await page.getByRole('button', { name: say('action_add'), exact: true }).click();
		await toldWhatToDo(page);
		await dialog(page)
			.getByRole('button', { name: say('action_cancel') })
			.click();
		await expect(dialog(page)).toBeHidden();
		await wall.bridge('press');
		await page.waitForTimeout(4000); // more than LedFx waits between two tries
		expect(await ledfx.call('GET', '/api/v2/hubs')).toEqual([]);
	} finally {
		await wall.bridge('open');
	}
});

test('an OpenRGB server is added by its name, and its keyboard shows the color', async ({
	page,
	ledfx
}) => {
	await page.goto('/#/add-device/openrgb');
	await page.locator('[data-field="address"]').getByRole('textbox').fill('openrgb');
	await page.getByRole('button', { name: say('action_add'), exact: true }).click();
	await expect(page.getByRole('list', { name: say('find_panel_found') })).toContainText(
		new RegExp(`\\b${keyboard().length}\\b`)
	);
	await page.getByRole('button', { name: `${say('action_add')} Keyboard` }).click();
	await expect(page.getByRole('link', { name: `${say('found_row_open')} Keyboard` })).toBeVisible();
	const light = await onlyLight(ledfx);
	for (const color of ['#ff0000', '#0000ff']) {
		await ledfx.setEffect(light, 'single_color', { ...COLOR, color });
		await expect.poll(() => [...new Set(keyboard())]).toEqual([color]);
	}
});
