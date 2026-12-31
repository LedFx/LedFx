import { startDesk } from '../scripts/services.ts';
import { expect, SHELF, test, read, removeAndConfirm, choose } from './fixtures/ledfx';
import { isGreen } from './fixtures/pixels';
import { m } from '../src/lib/paraglide/messages.js';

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
	await page.getByRole('link', { name: 'Add an integration' }).click();
	await page.getByRole('link', { name: /Lighting desk/ }).click();
	await expect(page.getByRole('region', { name: 'Before you start' })).toContainText('Art-Net');
	await page.getByRole('button', { name: 'Add', exact: true }).click();
	const part = page.getByRole('region', { name: 'What the desk does' });
	await expect(part).toContainText(m.dmx_links_silent());

	const desk = startDesk(3);
	desk.set(9, 255); // up all along, so it is not what was moved
	await expect(part).toContainText('Comes in: universe 3');

	// A button of the desk finds its own channel.
	await part.getByRole('button', { name: 'Add', exact: true }).click();
	const dialog = page.getByRole('dialog');
	const save = dialog.getByRole('button', { name: 'Save' });
	const box = (name: string) => dialog.getByRole('spinbutton', { name, exact: true });
	await expect(dialog.getByRole('status')).toContainText('Press the button on the desk');
	await dialog.getByLabel('Set of pads').click();
	await page.getByRole('option', { name: 'Stage', exact: true }).click();
	await expect(save).toBeDisabled();
	await dialog.getByRole('button', { name: 'Pad 2' }).click();
	desk.set(5, 255);
	await expect(dialog.getByRole('status')).toContainText('Found it');
	desk.set(5, 0);
	await expect(box('Channel')).toHaveValue('5');
	await expect(box('Universe')).toHaveValue('3');
	await save.click();
	await expect(dialog).toBeHidden();
	await expect(part.getByRole('listitem')).toContainText('Pad 2 of Stage');
	await expect(part.getByRole('listitem')).toContainText('Universe 3, channel 5');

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
	const press = part.getByRole('switch', { name: 'Pad 2 of Stage' });
	await press.click();
	await expect(press).not.toBeChecked();
	await expect.poll(presses).toBe(false);
	await press.click();
	await expect.poll(() => presses()).toBe(true);
	const all = part.getByRole('switch', { name: 'Lighting desk', exact: true });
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
	const here = page.getByRole('switch', { name: 'Let the lighting desk control “Stage”' });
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
	await choose(page, 'Pad 2 of Stage', 'Change…', part);
	await dialog.getByRole('button', { name: 'Plain color' }).click();
	await dialog.getByLabel('Lights').click();
	await page.getByRole('option', { name: 'Shelf strip' }).click();
	desk.set(11, 255);
	await expect(box('Dimmer')).toHaveValue('11');
	await expect(box('Blue')).toHaveValue('14');
	// While the fader stays up, what somebody types counts.
	await box('Blue').fill('20');
	await box('Blue').press('Tab');
	await page.waitForTimeout(500);
	await expect(box('Blue')).toHaveValue('20');
	await box('Blue').fill('14');
	// Enter saves, as in every dialog with a “Save”.
	await box('Blue').press('Enter');
	await expect(part.getByRole('switch', { name: 'Shelf strip: plain color' })).toBeChecked();
	expect(await read(request, mappings)).toMatchObject([{ id: kept, type: 'fixture' }]);
	desk.set(13, 255);
	await page.getByRole('link', { name: 'Lights' }).first().click();
	const preview = page.getByLabel('Live preview of “Shelf strip”');
	await expect.poll(() => isGreen(preview)).toBe(true);
	desk.stop();
	// The light can be kept from the desk on its own page, and so can a light of a venue.
	await page.goto(`/#/lights/${SHELF}`);
	const light = page.getByRole('switch', { name: 'Let the lighting desk control “Shelf strip”' });
	await light.click();
	const lightPaused = async () => (await read(request, `/api/v2/virtuals/${SHELF}`)).dmx_paused;
	await expect.poll(lightPaused).toBe(true);
	await light.click();
	await expect.poll(lightPaused).toBe(false);
	await page.goBack();

	await page.goBack();
	await choose(page, 'Shelf strip: plain color', 'Remove…', part);
	const asks = page.getByRole('dialog', { name: 'Remove “Shelf strip: plain color”?' });
	await expect(asks).toContainText('The lighting desk no longer does this with the lights.');
	await asks.getByRole('button', { name: 'Remove' }).click();
	await expect(part).toContainText('Nothing yet.');
	await removeAndConfirm(page);
	await expect(page.getByText('None yet.')).toBeVisible();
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
	const part = page.getByRole('region', { name: 'What the desk does' });
	const rows = part.getByRole('listitem');
	await expect(rows).toHaveCount(4);
	const dialog = page.getByRole('dialog');
	const save = dialog.getByRole('button', { name: 'Save' });
	const stored = async (at: number) => read(request, `${mappings}/${ids[at]}`);

	// It can be switched off as it is. Changing it says what is wrong.
	const loose = part.getByRole('switch', { name: 'Pad 4: no set chosen' });
	await loose.click();
	await expect.poll(async () => (await stored(0)).active).toBe(false);
	await choose(page, 'Pad 4: no set chosen', 'Change…', part);
	await expect(dialog.getByRole('alert')).toHaveText('A pad belongs to a set of pads. Choose one.');
	await dialog.getByLabel('Set of pads').click();
	await page.getByRole('option', { name: 'Stage', exact: true }).click();
	await dialog.getByRole('button', { name: 'Pad 1' }).click();
	await save.click();
	await expect(dialog).toBeHidden();
	await expect(rows.first()).toContainText('Pad 1 of Stage');
	expect(await stored(0)).toMatchObject({ pad_set_id: venue.id, pad_index: 0 });

	await choose(page, m.dmx_links_color_gone(), 'Change…', part);
	await expect(dialog.getByRole('alert')).toHaveText(m.dmx_link_dialog_light_gone());
	await expect(save).toBeDisabled();
	await dialog.getByLabel('Lights').click();
	await page.getByRole('option', { name: 'Shelf strip', exact: true }).click();
	await expect(dialog.getByRole('alert')).toBeHidden();
	await save.click();
	await expect(dialog).toBeHidden();
	expect(await stored(1)).toMatchObject({ virtual_id: SHELF });

	await choose(page, 'Pad 301 of Stage', 'Change…', part);
	await expect(dialog.getByRole('alert')).toHaveText('“Stage” has 2 pads. Choose one of them.');
	await expect(save).toBeDisabled();
	await dialog.getByRole('button', { name: 'Pad 2' }).click();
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
	const bad = rows.filter({ hasText: 'A link that can’t be used' });
	await expect(bad).toContainText('Remove it and add it again.');
	await expect(bad.getByRole('switch')).toHaveCount(0);
	await expect(bad.getByRole('button')).toHaveCount(1);
	await choose(page, 'A link that can’t be used', 'Remove…', bad);
	await dialog.getByRole('button', { name: 'Remove' }).click();
	await expect(rows).toHaveCount(4);
	await page.unrouteAll({ behavior: 'wait' });

	await request.delete(`/api/v2/integrations/${desk.id}`);
	await request.delete(`/api/v2/pad-sets/${venue.id}`);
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
	const part = page.getByRole('region', { name: 'What the desk does' });
	await part.getByRole('button', { name: 'Add', exact: true }).click();
	await page.getByRole('dialog').getByRole('link', { name: 'Make one under Color pads' }).click();
	await expect(page.getByRole('heading', { name: 'Color pads', level: 1 })).toBeVisible();
	await expect(page.getByRole('dialog')).toBeHidden();
	await page.getByRole('button', { name: 'New set of pads' }).click();
	await expect(page.getByRole('dialog').getByRole('textbox', { name: 'Name' })).toBeFocused();

	await request.delete(`/api/v2/integrations/${id}`);
});
