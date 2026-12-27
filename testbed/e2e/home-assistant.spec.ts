import { ACCOUNT } from '../setup/accounts.ts';
import { HomeAssistant } from '../setup/home-assistant.ts';
import { PORTS } from '../testbed.ts';
import { connectToBroker } from './broker.ts';
import { COLOR, expect, logged, test } from './fixtures.ts';

const home = new HomeAssistant(`http://localhost:${PORTS['Home Assistant']}`);
test.beforeAll(() => home.logIn());

/** A light of LedFx, as Home Assistant has it. */
const light = async (name: string) =>
	(await home.states()).find(
		({ entity_id, attributes }) =>
			entity_id.startsWith('light.') && attributes.friendly_name?.endsWith(name)
	);

test('Home Assistant gets each light, and turns one red', async ({ page, ledfx, wall }) => {
	const shelf = await ledfx.addShelf();
	await ledfx.addDevice('dummy', { name: 'Desk', pixel_count: 10 });
	await connectToBroker(page, 'mqtt_hass');
	await expect.poll(async () => (await light('Desk'))?.entity_id).toBeDefined();
	await expect.poll(async () => (await light('Shelf'))?.entity_id).toBeDefined();

	const { entity_id } = (await light('Shelf'))!;
	await home.act('light', 'turn_on', { entity_id, rgb_color: [255, 0, 0] });
	await wall.becomes('ddp', 50, '#ff0000');

	// And back: what is changed in LedFx shows there.
	await ledfx.setEffect(shelf, 'single_color', { ...COLOR, color: '#0000ff' });
	await expect.poll(async () => (await light('Shelf'))?.attributes.rgb_color).toEqual([0, 0, 255]);
	await home.act('light', 'turn_off', { entity_id });
	await expect.poll(async () => (await ledfx.light(shelf)).active).toBe(false);
});

test('a light that is added later gets there too', async ({ page, ledfx }) => {
	await connectToBroker(page, 'mqtt_hass');
	await ledfx.addDevice('dummy', { name: 'Later', pixel_count: 10 });
	await expect.poll(async () => (await light('Later'))?.entity_id).toBeDefined();
});

test('a sound server that is added later can be chosen there, until it is removed', async ({
	page,
	ledfx
}) => {
	const chooser = async () =>
		(await home.states()).find(({ attributes }) =>
			attributes.friendly_name?.endsWith('Audio Selector')
		);
	const attic = async () =>
		((await chooser())?.attributes.options as string[] | undefined)?.find((name) =>
			/attic$/i.test(name)
		);
	await ledfx.addDevice('dummy', { name: 'Doorbell', pixel_count: 10 });
	await connectToBroker(page, 'mqtt_hass');
	// The lights are the last that LedFx announces: from here on, only a change adds an input.
	await expect.poll(async () => (await light('Doorbell'))?.entity_id).toBeDefined();
	expect(await attic()).toBeUndefined();

	const { id } = await ledfx.addSendspin('Attic', 'ws://sendspin:8927/sendspin');
	await expect.poll(attic).toBeDefined();
	const option = await attic();
	await home.act('select', 'select_option', { entity_id: (await chooser())!.entity_id, option });
	await expect.poll(async () => (await chooser())?.state).toBe(option);
	const { active_device_index, devices } = await ledfx.call('GET', '/api/audio/devices');
	expect(devices[active_device_index]).toBe(option);

	await ledfx.call('DELETE', `/api/v2/sendspin-servers/${id}`);
	await expect.poll(attic).toBeUndefined();
});

test('Home Assistant gets a light whatever its name is, but not those that a Blender shows', async ({
	page,
	ledfx
}) => {
	const dummy = (name: string) => ledfx.addDevice('dummy', { name, pixel_count: 10 });
	const showing = async (name: string) => ({
		type: 'another_light',
		config: { virtual_id: await dummy(name) }
	});
	const parts = {
		mask: await showing('Circle'),
		foreground: await showing('Fire'),
		background: await showing('Sky')
	};
	await dummy('Scuba-mask');
	const shelf = await ledfx.addShelf();
	await ledfx.setEffect(shelf, 'blender', {}, parts);
	await connectToBroker(page, 'mqtt_hass');
	const shown = async () =>
		Promise.all(['Circle', 'Fire', 'Sky'].map(async (name) => (await light(name)) !== undefined));
	await expect.poll(async () => (await light('Shelf'))?.entity_id).toBeDefined();
	await expect.poll(async () => (await light('Scuba-mask'))?.entity_id).toBeDefined();
	expect(await shown()).toEqual([false, false, false]);

	// Lights like any other, once no Blender uses them. LedFx waits half a minute for that.
	await ledfx.setEffect(shelf, 'single_color', COLOR);
	await expect.poll(shown, { timeout: 45_000 }).toEqual([true, true, true]);
});

test('a scene is started from Home Assistant', async ({ page, ledfx, wall }) => {
	const shelf = await ledfx.addShelf();
	await ledfx.addScene('Evening', shelf, '#00ff00');
	await connectToBroker(page, 'mqtt_hass');
	const chooser = async () =>
		(await home.states()).find(({ attributes }) =>
			(attributes.options as string[] | undefined)?.includes('Evening')
		);
	await expect.poll(async () => (await chooser())?.entity_id).toBeDefined();
	const { entity_id } = (await chooser())!;
	await home.act('select', 'select_option', { entity_id, option: 'Evening' });
	await wall.becomes('ddp', 50, '#00ff00');
	await expect.poll(async () => (await chooser())?.state).toBe('Evening');
});

test('a wrong password is not connected, and the right one is', async ({ page, ledfx }) => {
	void ledfx; // starts and ends without integrations
	const start = new Date();
	const form = await connectToBroker(page, 'mqtt_hass', {}, 'wrong');
	await expect.poll(() => logged('mosquitto', start)).toContain('not authorised');
	await expect(page.getByText('Not connected', { exact: true })).toBeVisible();
	await form.getByLabel('Password', { exact: true }).fill(ACCOUNT.password);
	await form.getByRole('button', { name: 'Save' }).click();
	await expect(page.getByText('Connected', { exact: true })).toBeVisible();
});
