import { connect, createServer } from 'node:net';
import type { APIRequestContext, Page } from '@playwright/test';
import { startOscSender } from '../scripts/services.ts';
import { m } from '../src/lib/paraglide/messages.js';
import { choose, expect, read, removeAndConfirm, SHELF, test } from './fixtures/ledfx';
import { typeName } from './fixtures/names';
import { wider } from './fixtures/pages';
import { addScene, removeScene } from './fixtures/scenes';

const PORT = 8000;
const MAPPINGS = '/api/v2/control-mappings';
const config = { name: 'Phone', port: PORT };

// What the buttons and faders do stays when the integration is removed.
test.afterEach(async ({ request }) => {
	for (const { id } of await read(request, MAPPINGS)) await request.delete(`${MAPPINGS}/${id}`);
});

/** Its page, and what is on it. */
async function open(page: Page, request: APIRequestContext) {
	const made = await request.post('/api/v2/integrations', {
		data: { type: 'osc_control', config, active: true }
	});
	const { id } = await made.json();
	await page.goto(`/#/integrations/${id}`);
	await expect(page.getByText(m.integration_status_listening(), { exact: true })).toBeVisible();
	return { path: `/api/v2/integrations/${id}`, ...partsOf(page) };
}

function partsOf(page: Page) {
	const part = page.getByRole('region', { name: m.integration_guides_osc_use() });
	const dialog = page.getByRole('dialog');
	return {
		part,
		rows: part.getByRole('listitem'),
		add: part.getByRole('button', { name: m.action_add(), exact: true }),
		dialog,
		status: dialog.getByRole('status'),
		message: dialog.getByLabel(m.osc_link_dialog_message(), { exact: true }),
		save: dialog.getByRole('button', { name: m.action_save() }),
		/** Chooses an option of a field in the dialog. */
		async pick(field: string, option: string) {
			await dialog.getByLabel(field, { exact: true }).click();
			await page.getByRole('option', { name: option, exact: true }).click();
		}
	};
}

test('a button that somebody presses is found among what comes by itself, and starts a scene', async ({
	page,
	request
}) => {
	const scene = await addScene(request, 'Party', SHELF, 'rainbow');
	await page.goto('/#/settings');
	await page.getByRole('link', { name: m.page_add_integration() }).click();
	await page.getByRole('link', { name: typeName('integration', 'osc_control') }).click();
	await page.getByRole('button', { name: m.action_add(), exact: true }).click();
	const { part, rows, add, dialog, status, message, save, pick } = partsOf(page);
	await expect(part).toContainText(m.osc_links_silent({ port: String(PORT) }));
	await expect(part).toContainText(m.osc_links_empty());

	const phone = startOscSender(PORT);
	await expect(part).toContainText('/clock');
	await add.click();
	await expect(status).toHaveText(m.osc_link_dialog_use());
	const others = dialog.getByRole('list', { name: m.osc_link_dialog_others() });
	await expect(others).toContainText('/clock');
	await expect(message).toHaveValue('');
	await expect(save).toBeDisabled();

	phone.send('/1/push1', 1);
	await expect(message).toHaveValue('/1/push1');
	await expect(status).toHaveText(m.osc_link_dialog_found_value({ value: '1' }));
	phone.send('/1/push1', 0); // let go
	await expect(status).toHaveText(m.osc_link_dialog_found());
	await expect(others).toBeHidden();
	await expect(save).toBeDisabled();
	await pick(m.osc_link_dialog_does(), m.osc_link_dialog_does_scene());
	await expect(save).toBeDisabled();
	await pick(m.osc_link_dialog_scene(), 'Party');
	await save.click();
	await expect(dialog).toBeHidden();
	await expect(rows).toContainText([m.osc_links_start({ name: 'Party' })]);
	await expect(rows).toContainText(['/1/push1']);
	// Found while it was set up, it did nothing yet. The clock doesn't take its place.
	await expect(part).toContainText(m.osc_links_ready());

	phone.send('/1/push1', 1);
	await expect(part).toContainText(m.osc_links_did_start({ name: 'Party' }));
	const isActive = async () =>
		(await read(request, '/api/v2/scenes')).find(({ id }: { id: string }) => id === scene).active;
	await expect.poll(isActive).toBe(true);

	// A message does one thing. Another button is found as well.
	await add.click();
	await message.fill('/1/push1');
	await expect(dialog.getByRole('alert')).toHaveText(
		m.osc_link_dialog_taken({ name: m.osc_links_start({ name: 'Party' }) })
	);
	await dialog.getByRole('button', { name: m.osc_link_dialog_use_another() }).click();
	phone.send('/13.13.1.6.1', 'Flash', 1);
	await expect(message).toHaveValue('/13.13.1.6.1 Flash');
	await expect(dialog.getByRole('alert')).toBeHidden();
	await page.keyboard.press('Escape');
	await expect(dialog).toBeHidden();

	phone.stop();
	await removeAndConfirm(page);
	await expect(page.getByText(m.integration_list_empty())).toBeVisible();
	expect(await read(request, MAPPINGS)).toHaveLength(1);
	await removeScene(request, scene);
});

test('a fader fills in its range, and sets the brightness', async ({ page, request }) => {
	await page.setViewportSize({ width: 390, height: 844 });
	const { part, path, rows, add, dialog, status, message, save, pick } = await open(page, request);
	const phone = startOscSender(PORT);
	await expect(part).toContainText('/clock');
	await add.click();
	await expect(dialog.getByRole('list')).toContainText('/clock');
	phone.send('/fader', 20);
	await expect(message).toHaveValue('/fader');
	await pick(m.osc_link_dialog_does(), m.osc_link_dialog_does_brightness());
	const from = dialog.getByLabel(m.osc_link_dialog_dark_at());
	const to = dialog.getByLabel(m.osc_link_dialog_full_at());
	await expect(to).toHaveValue('100');
	await expect(status).toHaveText(m.osc_link_dialog_sends({ value: '20', percent: 20 }));
	phone.send('/fader', 127);
	await expect(to).toHaveValue('127');
	await expect(status).toHaveText(m.osc_link_dialog_sends({ value: '127', percent: 100 }));

	// What somebody types stays, and can be upside down.
	await from.fill('127');
	await from.press('Tab');
	await expect(dialog.getByRole('alert')).toHaveText(m.osc_link_dialog_range_same());
	await expect(save).toBeDisabled();
	await to.fill('0');
	await to.press('Tab');
	phone.send('/fader', 200);
	await expect(status).toHaveText(m.osc_link_dialog_sends({ value: '200', percent: 0 }));
	await expect(to).toHaveValue('0');
	expect(await wider(page)).toBe(0);
	await save.click();
	await expect(dialog).toBeHidden();
	await expect(rows).toContainText([m.osc_links_all_brightness()]);
	await expect(rows).toContainText([
		m.osc_links_range({ message: '/fader', from: '127', to: '0' })
	]);

	const before = (await read(request, '/api/v2/config')).global_brightness;
	phone.send('/fader', 63.5);
	await expect(part).toContainText(m.osc_links_did_all_brightness());
	const brightness = async () => (await read(request, '/api/v2/config')).global_brightness;
	await expect.poll(brightness).toBe(0.5);
	expect(await wider(page)).toBe(0);

	// The range that is stored stays while it is changed.
	await choose(page, m.osc_links_all_brightness(), m.action_change_more(), part);
	await expect(from).toHaveValue('127');
	phone.send('/fader', 255);
	await expect(status).toHaveText(m.osc_link_dialog_sends({ value: '255', percent: 0 }));
	await expect(from).toHaveValue('127');
	await pick(m.shared_lights(), 'Shelf strip');
	await save.click();
	await expect(dialog).toBeHidden();
	expect(await read(request, MAPPINGS)).toMatchObject([
		{
			control: { message: '/fader', sends_at_bottom: 127, sends_at_top: 0 },
			action: { virtual_id: SHELF }
		}
	]);

	phone.stop();
	await request.delete(path);
	await request.patch('/api/v2/config', { data: { global_brightness: before } });
});

test('a message that nothing is set up for can be added at once', async ({ page, request }) => {
	const scene = await addScene(request, 'Evening', SHELF, 'rainbow');
	const { part, path, rows, dialog, message, save, pick } = await open(page, request);
	const phone = startOscSender(PORT);
	await expect(part).toContainText('/clock');
	phone.send('/dark', 1);
	await expect(part).toContainText('/dark');
	await expect(part).toContainText(m.osc_links_not_set_up());
	await part.getByRole('button', { name: m.osc_links_add_message() }).click();
	await expect(message).toHaveValue('/dark');
	await pick(m.osc_link_dialog_does(), m.osc_link_dialog_does_off());
	await dialog.getByRole('button', { name: m.osc_link_dialog_follow() }).click();
	await expect(dialog).toContainText(m.osc_link_dialog_follow_off_about());
	await save.click();
	await expect(dialog).toBeHidden();

	const areOff = async () => (await read(request, '/api/v2/system')).lights_off;
	await expect(rows).toContainText([m.osc_links_off()]);
	phone.send('/dark', 0);
	phone.send('/dark', 1);
	await expect.poll(areOff).toBe(true);
	await expect(part).toContainText(m.osc_links_did_off());
	phone.send('/dark', 0);
	await expect.poll(areOff).toBe(false);

	// Switched off, it does nothing, and the page says why.
	await part.getByRole('switch', { name: m.osc_links_off() }).click();
	await expect.poll(async () => (await read(request, MAPPINGS))[0].active).toBe(false);
	phone.send('/dark', 1);
	await expect(part).toContainText(m.osc_links_switched_off({ name: m.osc_links_off() }));
	expect(await areOff()).toBe(false);

	// Its scene was removed: the page says so, and it can start another.
	const [{ id }] = await read(request, MAPPINGS);
	const action = { type: 'start_scene', scene_id: scene };
	await request.patch(`${MAPPINGS}/${id}`, { data: { action, active: true } });
	await expect(rows).toContainText([m.osc_links_start({ name: 'Evening' })]);
	await removeScene(request, scene);
	await expect(rows).toContainText([m.osc_links_start_gone_scene()]);
	phone.send('/dark', 0);
	phone.send('/dark', 1);
	await expect(part).not.toContainText(m.osc_links_ready());
	await choose(page, m.osc_links_start_gone_scene(), m.action_change_more(), part);
	await expect(save).toBeDisabled();
	await pick(m.osc_link_dialog_does(), m.osc_link_dialog_does_next());
	await save.click();
	await expect(rows).toContainText([m.osc_links_next()]);

	await choose(page, m.osc_links_next(), m.action_remove_more(), part);
	await dialog.getByRole('button', { name: m.action_remove() }).click();
	await expect(part).toContainText(m.osc_links_empty());
	expect(await read(request, MAPPINGS)).toEqual([]);
	phone.stop();
	await request.delete(path);
});

test('a fader that does several things says which it did', async ({ page, request }) => {
	const { part, path, rows, dialog, save, pick } = await open(page, request);
	const shelf = 'Shelf strip';
	const slider = { type: 'effect_slider', virtual_id: SHELF, setting: 'blur' };
	const control = { type: 'osc', message: '/fader' };
	const add = async (action: object, active = true) =>
		expect((await request.post(MAPPINGS, { data: { control, action, active } })).status()).toBe(
			201
		);
	await add({ type: 'brightness', virtual_id: SHELF }, false);
	await add({ ...slider, effect_type: 'scan' });
	const brightness = m.osc_links_brightness({ name: shelf });
	const blur = m.osc_links_slider({ setting: 'Blur', name: shelf });
	const onlyWithScan = m.osc_links_slider_only_with({
		moves: blur,
		effect: typeName('effect', 'scan')
	});
	await expect(rows).toContainText([brightness, onlyWithScan]);

	const before = (await read(request, `/api/v2/virtuals/${SHELF}`)).effect;
	const run = async (type: string) =>
		expect((await request.put(`/api/v2/virtuals/${SHELF}/effect`, { data: { type } })).ok()).toBe(
			true
		);
	await run('rainbow');
	const phone = startOscSender(PORT);
	// What the page has with its first list isn't new to it.
	await expect(part).toContainText('/clock');
	phone.send('/fader', 0.5);
	await expect(part).toContainText(m.osc_links_not_now());
	await run('scan');
	phone.send('/fader', 0.6);
	await expect(part).toContainText(m.osc_links_did_slider({ name: onlyWithScan }));

	// The other one can be changed beside it, but not to what is there already.
	await choose(page, brightness, m.action_change_more(), part);
	await expect(save).toBeEnabled();
	await pick(m.shared_lights(), m.shared_all_lights());
	await save.click();
	await expect(dialog).toBeHidden();
	await expect(rows).toContainText([m.osc_links_all_brightness(), onlyWithScan]);

	phone.stop();
	await request.delete(path);
	await request.put(`/api/v2/virtuals/${SHELF}/effect`, {
		data: { type: before.type, config: before.config }
	});
});

test('what comes in moves nothing that somebody is about to press', async ({ page, request }) => {
	const { part, path, rows } = await open(page, request);
	await request.post(MAPPINGS, {
		data: { control: { type: 'osc', message: '/next' }, action: { type: 'next_scene' } }
	});
	await expect(rows).toContainText([m.osc_links_next()]);
	const phone = startOscSender(PORT);
	// Of two that are new at once, the page takes the first one.
	await expect(part.locator('code')).toHaveText('/clock');
	const addIt = part.getByRole('button', { name: m.osc_links_add_message() });
	const place = async () => (await part.getByRole('list').boundingBox())!.y;
	// On a phone, in a narrow column beside the settings, and in a wide one.
	for (const width of [320, 390, 1024, 1440]) {
		await page.setViewportSize({ width, height: 800 });
		await expect.poll(() => page.evaluate(() => document.getAnimations().length)).toBe(0);
		phone.send('/next', 1);
		await expect(part.locator('code')).toHaveText('/next');
		await expect(addIt).toBeHidden();
		const before = await place();
		// As long as one can be, in a font that is higher than the others.
		await page.addStyleTag({ content: 'code { font-size: 20px !important }' });
		const long = `/${width}${'/long'.repeat(36)}`;
		phone.send(long, 0.123456);
		await expect(part.locator('code')).toHaveText(long);
		await expect(addIt).toBeVisible();
		expect(await place(), `at ${width} pixels`).toBe(before);
		expect(await wider(page)).toBe(0);
		await page.waitForTimeout(2100); // or /next would be one that comes by itself
	}
	phone.stop();
	await request.delete(path);
});

test('a button presses a color pad', async ({ page, request }) => {
	const venue = await (await request.post('/api/v2/pad-sets', { data: { name: 'Stage' } })).json();
	const grid = { rows: 1, columns: 2, pads: [{ color: '#ff0000' }, { color: '#00ff00' }] };
	await request.patch(`/api/v2/pad-sets/${venue.id}`, {
		data: { virtual_ids: [SHELF], grid }
	});
	const { path, rows, add, dialog, message, save, pick } = await open(page, request);
	await add.click();
	await message.fill('/pad');
	await pick(m.osc_link_dialog_does(), m.osc_link_dialog_does_pad());
	await pick(m.dmx_link_dialog_venue(), 'Stage');
	await expect(save).toBeDisabled();
	await dialog.getByRole('button', { name: m.shared_pad({ number: 2 }) }).click();
	// Enter saves, as in every dialog with a “Save”.
	await message.press('Enter');
	await expect(rows).toContainText([m.osc_links_pad({ pad: 2, name: 'Stage' })]);
	const phone = startOscSender(PORT);
	phone.send('/pad', 1);
	const pressed = async () =>
		(await read(request, `/api/v2/pad-sets/${venue.id}`)).active_pad_index;
	await expect.poll(pressed).toBe(1);
	phone.stop();
	await request.delete(path);
	await request.delete(`/api/v2/pad-sets/${venue.id}`);
});

test('says which of its two ports another program has', async ({ page, request }) => {
	const other = createServer();
	await new Promise<void>((done) => other.listen(PORT, '0.0.0.0', done));
	const { part, path } = await open(page, request);
	const shown = page.getByText(m.osc_links_no_port({ protocol: 'TCP' }));
	await expect(shown).toBeVisible();
	await expect(part).toContainText(m.osc_links_no_port_about({ protocol: 'TCP', other: 'UDP' }));
	const phone = startOscSender(PORT);
	await expect(part).toContainText('/clock');
	phone.stop();
	await new Promise<void>((done) => other.close(() => done()));
	for (const active of [false, true]) await request.patch(path, { data: { active } });
	await expect(shown).toBeHidden();

	// Companion's "TCP (Raw)" never says where a message ends.
	const noFrames = page.getByText(m.osc_links_no_frames(), { exact: true });
	await expect(noFrames).toBeHidden();
	const raw = connect(PORT, '127.0.0.1');
	raw.on('error', () => {}); // LedFx ends it
	raw.write('/a'.repeat(10_000));
	await expect(noFrames).toBeVisible();
	await expect(part).toContainText(m.osc_links_unreadable({ count: 1 }));
	await page.reload();
	await expect(part).toContainText(m.osc_links_no_frames_about());
	raw.destroy();
	await request.delete(path);
});
