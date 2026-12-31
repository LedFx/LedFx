import type { Page } from '@playwright/test';
import { QlcPlus } from '../setup/qlcplus.ts';
import { PORTS } from '../testbed.ts';
import { expect, type LedFx, test } from './fixtures.ts';
import { say } from './texts.ts';

/** Its first lamp is on while "Strobe" is, "Master" sets the second, and the third is on while "Flash" is held. */
const LAMPS = 3;
/** Their numbers in the project. */
const [STROBE, MASTER, FLASH] = [1, 2, 3];
let qlc: QlcPlus;
const lamps = () => qlc.dmxValues(LAMPS);
test.beforeAll(async () => (qlc = await QlcPlus.connect(`localhost:${PORTS['QLC+']}`)));
// It keeps what a test did to it, also one that failed halfway.
test.afterEach(async () => {
	if ((await lamps())[0] !== 0) qlc.press(STROBE);
	qlc.set(MASTER, 0);
	qlc.set(FLASH, 0);
	await expect.poll(lamps).toEqual([0, 0, 0]);
});
test.afterAll(() => qlc.close());

async function makeScenes(ledfx: LedFx, ...names: string[]) {
	const desk = await ledfx.addDevice('dummy', { name: 'Desk', pixel_count: 10 });
	const effect = { type: 'rainbow', config: {} };
	const virtuals = [{ virtual_id: desk, action: 'activate', effect }];
	const start: (() => Promise<unknown>)[] = [];
	for (const name of names) {
		const { id } = await ledfx.call('POST', '/api/v2/scenes', { name, virtuals });
		start.push(() => ledfx.activateScene(id));
	}
	return start;
}

async function connect(page: Page) {
	await page.goto('/#/add-integration/qlc');
	await page.locator('[data-field="ip_address"]').getByRole('textbox').fill('qlcplus');
	await page.getByRole('button', { name: say('action_add'), exact: true }).click();
	await expect(page.getByText(say('integration_status_connected'), { exact: true })).toBeVisible({
		timeout: 15_000
	});
}

/** What QLC+ does when a scene starts: a slider's number, or what happens to a button. */
async function link(
	page: Page,
	scene: string,
	values: Record<string, number | 'press' | 'let go'>
) {
	const dialog = page.getByRole('dialog');
	await page.getByRole('button', { name: say('action_add'), exact: true }).click();
	await dialog.getByLabel(say('qlc_link_dialog_when')).click();
	await page.getByRole('option', { name: say('happenings_scene_starts', { name: scene }) }).click();
	for (const [widget, value] of Object.entries(values)) {
		await dialog.getByRole('checkbox', { name: widget }).click();
		if (typeof value === 'number') {
			const number = dialog.getByRole('spinbutton', { name: widget });
			await number.fill(String(value));
			await number.press('Tab');
		} else if (value === 'let go') {
			await dialog
				.getByRole('combobox', { name: say('qlc_link_dialog_button', { name: widget }) })
				.click();
			await page.getByRole('option', { name: say('qlc_link_dialog_let_go') }).click();
		}
	}
	await dialog.getByRole('button', { name: say('action_save') }).click();
	await expect(dialog).toBeHidden();
}

test('scenes of LedFx press buttons and move a slider in QLC+', async ({ page, ledfx }) => {
	const [startEvening, startNight] = await makeScenes(ledfx, 'Evening', 'Night');
	await connect(page);
	await link(page, 'Evening', { Strobe: 'press', Master: 128, Flash: 'press' });
	await link(page, 'Night', { 'Stop all': 'press', Master: 0, Flash: 'let go' });
	await startEvening!();
	await expect.poll(lamps).toEqual([255, 128, 255]);
	await startNight!();
	await expect.poll(lamps).toEqual([0, 0, 0]);
});

test('a second press turns a toggle button off', async ({ page, ledfx }) => {
	const [start] = await makeScenes(ledfx, 'Evening');
	await connect(page);
	await link(page, 'Evening', { Strobe: 'press' });
	await start!();
	await expect.poll(lamps).toEqual([255, 0, 0]);
	await start!();
	await expect.poll(lamps).toEqual([0, 0, 0]);
});

test('a button in QLC+ presses a pad in LedFx, over Art-Net', async ({ page, ledfx }) => {
	const light = await ledfx.addDevice('dummy', { name: 'Desk', pixel_count: 10 });
	const venue = await ledfx.call('POST', '/api/v2/pad-sets', { name: 'Stage' });
	await ledfx.call('PATCH', `/api/v2/pad-sets/${venue.id}`, { virtual_ids: [light] });

	await page.goto('/#/add-integration/dmx_input');
	await page.getByRole('button', { name: say('action_add'), exact: true }).click();
	const part = page.getByRole('region', { name: say('integration_guides_desk_use') });
	await expect(part.getByText(/\b0\b/)).toBeVisible({ timeout: 15_000 }); // the universe that comes in

	await part.getByRole('button', { name: say('action_add'), exact: true }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByLabel(say('dmx_link_dialog_venue')).click();
	await page.getByRole('option', { name: 'Stage' }).click();
	await dialog.getByRole('button', { name: say('shared_pad', { number: 2 }), exact: true }).click();
	await expect(dialog.getByRole('status')).toContainText(say('dmx_link_dialog_press_move'));
	qlc.press(STROBE);
	// The channel is 1 before too, so only this tells that the press arrived.
	await expect(dialog.getByRole('status')).toContainText(say('dmx_link_dialog_found'));
	await expect(dialog.getByRole('spinbutton', { name: say('dmx_channel') })).toHaveValue('1');
	qlc.press(STROBE);
	await dialog.getByRole('button', { name: say('action_save') }).click();
	await expect(part.getByRole('listitem')).toContainText(
		say('dmx_links_pad', { pad: 2, name: 'Stage' })
	);

	const pressed = async () =>
		(await ledfx.call('GET', `/api/v2/pad-sets/${venue.id}`)).active_pad_index as number | null;
	await expect.poll(pressed).toBe(null);
	qlc.press(STROBE);
	await expect.poll(pressed).toBe(1);
	qlc.press(STROBE);
	await expect.poll(pressed).toBe(null);
});
