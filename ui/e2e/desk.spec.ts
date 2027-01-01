import { createSocket } from 'node:dgram';
import { startDesk } from '../scripts/services.ts';
import { expect, SHELF, test, read, removeAndConfirm, choose } from './fixtures/ledfx';
import { isGreen } from './fixtures/pixels';
import { m } from '../src/lib/paraglide/messages.js';
import { typeName } from './fixtures/names';

test('a lighting desk presses a pad, and its faders set a plain color', async ({
	page,
	request
}) => {
	const made = await request.post('/api/v2/pad-sets', { data: { name: 'Stage' } });
	const venue = await made.json();
	const grid = { rows: 1, columns: 2, pads: [{ color: '#ff0000' }, { color: '#00ff00' }] };
	const data = { virtual_ids: [SHELF], grid };
	await request.patch(`/api/v2/pad-sets/${venue.id}`, { data });

	await page.goto('/#/settings');
	await page.getByRole('link', { name: m.page_add_integration() }).click();
	await page.getByRole('link', { name: typeName('integration', 'dmx_input') }).click();
	await expect(page.getByRole('region', { name: m.integration_guide_needs() })).toContainText(
		typeName('device', 'artnet')
	);
	await page.getByRole('button', { name: m.action_add(), exact: true }).click();
	const part = page.getByRole('region', { name: m.integration_guides_desk_use() });
	await expect(part).toContainText(m.dmx_links_silent());
	// It can't tell whether a desk is there, so it isn't "connected" to one.
	await expect(page.getByText(m.integration_status_listening(), { exact: true })).toBeVisible();

	const desk = startDesk(3);
	desk.set(9, 255); // up all along, so it is not what was moved
	await expect(part).toContainText(m.dmx_links_heard({ count: 1, universes: '3' }));

	// A button of the desk finds its own channel.
	await part.getByRole('button', { name: m.action_add(), exact: true }).click();
	const dialog = page.getByRole('dialog');
	const save = dialog.getByRole('button', { name: m.action_save() });
	const box = (name: string) => dialog.getByRole('spinbutton', { name, exact: true });
	await expect(dialog.getByRole('status')).toContainText(m.dmx_link_dialog_press_move());
	await dialog.getByLabel(m.dmx_link_dialog_venue()).click();
	await page.getByRole('option', { name: 'Stage', exact: true }).click();
	await expect(save).toBeDisabled();
	await dialog.getByRole('button', { name: m.shared_pad({ number: 2 }) }).click();
	desk.set(5, 255);
	await expect(dialog.getByRole('status')).toContainText(m.dmx_link_dialog_found());
	await expect(box(m.dmx_channel())).toHaveValue('5');
	desk.set(5, 0);
	await expect(box(m.dmx_link_dialog_universe())).toHaveValue('3');
	await save.click();
	await expect(dialog).toBeHidden();
	await expect(part.getByRole('listitem')).toContainText(
		m.dmx_links_pad({ pad: 2, name: 'Stage' })
	);
	await expect(part.getByRole('listitem')).toContainText(
		m.dmx_links_summary_press({ universe: 3, channel: 5 })
	);

	const pressed = async () =>
		(await read(request, `/api/v2/pad-sets/${venue.id}`)).active_pad_index;
	desk.set(5, 255);
	await expect.poll(pressed).toBe(1);
	desk.set(5, 0);
	await expect.poll(pressed).toBe(null);

	/** Whether the button on the desk presses the pad. */
	const presses = async () => {
		desk.set(5, 255);
		await page.waitForTimeout(300);
		const isPressed = (await pressed()) === 1;
		desk.set(5, 0);
		await expect.poll(pressed).toBe(null);
		return isPressed;
	};
	const deskPaused = async () => (await read(request, '/api/v2/integrations'))[0].dmx_paused;

	// Off, and paused, it does nothing.
	const press = part.getByRole('switch', { name: m.dmx_links_pad({ pad: 2, name: 'Stage' }) });
	await press.click();
	await expect(press).not.toBeChecked();
	await expect.poll(presses).toBe(false);
	await press.click();
	await expect.poll(() => presses()).toBe(true);
	const all = part.getByRole('switch', { name: m.desk_switch_label(), exact: true });
	await all.click();
	await expect.poll(deskPaused).toBe(true);
	expect(await presses()).toBe(false);
	await page.reload();
	await expect(all).not.toBeChecked();
	await all.click();
	await expect(all).toBeChecked();
	await expect.poll(deskPaused).toBe(false);
	expect(await presses()).toBe(true);

	// One venue can be left out, on its own page.
	await page.goto(`/#/pads/${venue.id}`);
	const here = page.getByRole('switch', { name: m.desk_switch_name({ name: 'Stage' }) });
	await here.click();
	await expect(here).not.toBeChecked();
	const venuePaused = async () => (await read(request, `/api/v2/pad-sets/${venue.id}`)).dmx_paused;
	await expect.poll(venuePaused).toBe(true);
	expect(await presses()).toBe(false);
	await here.click();
	await expect.poll(venuePaused).toBe(false);
	expect(await presses()).toBe(true);
	await page.goBack();

	// The same link becomes a plain color: a dimmer, and three colors after it.
	const [desks] = await read(request, '/api/v2/integrations');
	const mappings = `/api/v2/integrations/${desks.id}/mappings`;
	const [{ id: kept }] = await read(request, mappings);
	await choose(page, m.dmx_links_pad({ pad: 2, name: 'Stage' }), m.action_change_more(), part);
	await dialog.getByRole('button', { name: m.dmx_link_dialog_wash() }).click();
	await dialog.getByLabel(m.shared_lights()).click();
	await page.getByRole('option', { name: 'Shelf strip' }).click();
	desk.set(11, 255);
	await expect(box(m.dmx_dimmer())).toHaveValue('11');
	await expect(box(m.dmx_blue())).toHaveValue('14');
	// While the fader stays up, what somebody types counts.
	await box(m.dmx_blue()).fill('20');
	await box(m.dmx_blue()).press('Tab');
	await page.waitForTimeout(500);
	await expect(box(m.dmx_blue())).toHaveValue('20');
	await box(m.dmx_blue()).fill('14');
	// Enter saves, as in every dialog with a “Save”.
	await box(m.dmx_blue()).press('Enter');
	await expect(
		part.getByRole('switch', { name: m.dmx_links_wash({ name: 'Shelf strip' }) })
	).toBeChecked();
	expect(await read(request, mappings)).toMatchObject([{ id: kept, type: 'fixture' }]);
	desk.set(13, 255);
	await page.getByRole('link', { name: m.page_lights() }).first().click();
	const preview = page.getByLabel(m.light_preview_label({ name: 'Shelf strip' }));
	await expect.poll(() => isGreen(preview)).toBe(true);
	desk.stop();
	// The light can be kept from the desk on its own page, and so can a light of a venue.
	await page.goto(`/#/lights/${SHELF}`);
	const light = page.getByRole('switch', { name: m.desk_switch_name({ name: 'Shelf strip' }) });
	await light.click();
	const lightPaused = async () => (await read(request, `/api/v2/virtuals/${SHELF}`)).dmx_paused;
	await expect.poll(lightPaused).toBe(true);
	await light.click();
	await expect.poll(lightPaused).toBe(false);
	await page.goBack();

	await page.goBack();
	await choose(page, m.dmx_links_wash({ name: 'Shelf strip' }), m.action_remove_more(), part);
	const asks = page.getByRole('dialog', {
		name: m.remove_title({ name: m.dmx_links_wash({ name: 'Shelf strip' }) })
	});
	await asks.getByRole('button', { name: m.action_remove() }).click();
	await expect(part).toContainText(m.dmx_links_empty());
	await removeAndConfirm(page);
	await expect(page.getByText(m.integration_list_empty())).toBeVisible();
	await request.delete(`/api/v2/pad-sets/${venue.id}`);
});

test('a link that an older LedFx stored says what has to change, at the control', async ({
	page,
	request
}) => {
	const venue = await (await request.post('/api/v2/pad-sets', { data: { name: 'Stage' } })).json();
	const grid = { rows: 1, columns: 2, pads: [{ color: '#ff0000' }, { color: '#00ff00' }] };
	await request.patch(`/api/v2/pad-sets/${venue.id}`, { data: { grid } });
	const desk = await (
		await request.post('/api/v2/integrations', {
			data: { type: 'dmx_input', config: { name: 'Old desk' } }
		})
	).json();
	const mappings = `/api/v2/integrations/${desk.id}/mappings`;
	// What the old API takes, and the new one no longer does.
	const color = { type: 'color', channels: [1, 2, 3] };
	for (const mapping of [
		{ type: 'trigger', channels: [1], pad_index: 3 },
		{ ...color, virtual_id: 'vrt_0000000000' },
		{ type: 'trigger', channels: [2], venue_id: venue.id, pad_index: 300 },
		{ ...color, virtual_id: SHELF, name: 'x'.repeat(200) }
	]) {
		const sent = await request.post(`/api/integrations/dmx_input/${desk.id}`, {
			data: { mapping }
		});
		expect(await sent.json()).toMatchObject({ status: 'success' });
	}
	const ids = (await read(request, mappings)).map(({ id }: { id: string }) => id);

	await page.goto(`/#/integrations/${desk.id}`);
	const part = page.getByRole('region', { name: m.integration_guides_desk_use() });
	const rows = part.getByRole('listitem');
	await expect(rows).toHaveCount(4);
	const dialog = page.getByRole('dialog');
	const save = dialog.getByRole('button', { name: m.action_save() });
	const stored = async (at: number) => read(request, `${mappings}/${ids[at]}`);

	// It can be switched off as it is. Changing it says what is wrong.
	const loose = part.getByRole('switch', { name: m.dmx_links_pad_none({ pad: 4 }) });
	await loose.click();
	await expect.poll(async () => (await stored(0)).active).toBe(false);
	await choose(page, m.dmx_links_pad_none({ pad: 4 }), m.action_change_more(), part);
	await expect(dialog.getByRole('alert')).toHaveText(m.dmx_link_dialog_pad_needs_venue());
	await dialog.getByLabel(m.dmx_link_dialog_venue()).click();
	await page.getByRole('option', { name: 'Stage', exact: true }).click();
	await dialog.getByRole('button', { name: m.shared_pad({ number: 1 }) }).click();
	await save.click();
	await expect(dialog).toBeHidden();
	await expect(rows.first()).toContainText(m.dmx_links_pad({ pad: 1, name: 'Stage' }));
	expect(await stored(0)).toMatchObject({ pad_set_id: venue.id, pad_index: 0 });

	await choose(page, m.dmx_links_color_gone(), m.action_change_more(), part);
	await expect(dialog.getByRole('alert')).toHaveText(m.dmx_link_dialog_light_gone());
	await expect(save).toBeDisabled();
	await dialog.getByLabel(m.shared_lights()).click();
	await page.getByRole('option', { name: 'Shelf strip', exact: true }).click();
	await expect(dialog.getByRole('alert')).toBeHidden();
	await save.click();
	await expect(dialog).toBeHidden();
	expect(await stored(1)).toMatchObject({ virtual_id: SHELF });

	await choose(page, m.dmx_links_pad({ pad: 301, name: 'Stage' }), m.action_change_more(), part);
	await expect(dialog.getByRole('alert')).toHaveText(
		m.dmx_link_dialog_pads({ name: 'Stage', count: 2 })
	);
	await expect(save).toBeDisabled();
	await dialog.getByRole('button', { name: m.shared_pad({ number: 2 }) }).click();
	await save.click();
	await expect(dialog).toBeHidden();
	expect(await stored(2)).toMatchObject({ pad_index: 1 });

	// A setting that the page does not show stays as it is.
	await rows.nth(3).getByRole('switch').click();
	await expect.poll(async () => (await stored(3)).active).toBe(false);
	expect((await stored(3)).name).toHaveLength(200);

	// LedFx tells of a change that somebody else makes.
	const added = await request.post(mappings, {
		data: { type: 'color', channels: { r: 1, g: 2, b: 3 }, pad_set_id: venue.id }
	});
	expect(added.status()).toBe(201);
	await expect(rows).toHaveCount(5);
	await request.delete(`${mappings}/${(await added.json()).id}`);
	await expect(rows).toHaveCount(4);

	// Only a config of an older version holds one that can't be read at all, so it is put in the list.
	let broken = [
		{
			id: 'map_old',
			stored: { type: 'gone' },
			type: 'unusable',
			errors: [{ loc: ['stored', 'type'], msg: 'There is no such type', type: 'enum' }]
		}
	];
	await page.route('**/api/v2/integrations/*/mappings{,/*}', async (route) => {
		if (route.request().url().endsWith('/map_old')) {
			broken = [];
			return route.fulfill({ status: 204 });
		}
		const real = await route.fetch();
		await route.fulfill({ json: [...(await real.json()), ...broken] });
	});
	await page.reload();
	const bad = rows.filter({ hasText: m.dmx_links_broken() });
	const reasons = 'There is no such type.';
	await expect(bad).toContainText(m.dmx_links_broken_why({ reasons }));
	await expect(bad.getByRole('switch')).toHaveCount(0);
	await expect(bad.getByRole('button')).toHaveCount(1);
	await choose(page, m.dmx_links_broken(), m.action_remove_more(), bad);
	await dialog.getByRole('button', { name: m.action_remove() }).click();
	await expect(rows).toHaveCount(4);
	await page.unrouteAll({ behavior: 'wait' });

	await request.delete(`/api/v2/integrations/${desk.id}`);
	await request.delete(`/api/v2/pad-sets/${venue.id}`);
});

test('a port that another program has is not one that LedFx listens on', async ({
	page,
	request
}) => {
	const other = createSocket('udp4');
	await new Promise<void>((done) => other.bind(6454, '0.0.0.0', done));
	const made = await request.post('/api/v2/integrations', {
		data: { type: 'dmx_input', config: { name: 'Desk' }, active: true }
	});
	const address = `/integrations/${(await made.json()).id}`;

	await page.goto(`/#${address}`);
	await expect(page.getByText(m.integration_status_not_listening(), { exact: true })).toBeVisible();

	// Once the port is free, it does.
	await new Promise<void>((done) => other.close(done));
	for (const active of [false, true])
		await request.patch(`/api/v2${address}`, { data: { active } });
	await expect(page.getByText(m.integration_status_listening(), { exact: true })).toBeVisible();

	await request.delete(`/api/v2${address}`);
});

test('without a set of pads, a button of the desk leads to where one is made', async ({
	page,
	request
}) => {
	const made = await request.post('/api/v2/integrations', {
		data: { type: 'dmx_input', config: { name: 'Desk' } }
	});
	const { id } = await made.json();

	await page.goto(`/#/integrations/${id}`);
	const part = page.getByRole('region', { name: m.integration_guides_desk_use() });
	await part.getByRole('button', { name: m.action_add(), exact: true }).click();
	await page.getByRole('dialog').getByRole('link').click();
	await expect(page.getByRole('heading', { name: m.page_venues(), level: 1 })).toBeVisible();
	await expect(page.getByRole('dialog')).toBeHidden();
	await page.getByRole('button', { name: m.shared_new_venue() }).click();
	await expect(
		page.getByRole('dialog').getByRole('textbox', { name: m.shared_name() })
	).toBeFocused();

	await request.delete(`/api/v2/integrations/${id}`);
});
