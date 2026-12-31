// Services that go and come back while LedFx uses them, and LedFx itself.
import type { Page } from '@playwright/test';
import { HomeAssistant } from '../setup/home-assistant.ts';
import { PORTS } from '../testbed.ts';
import { connectToBroker, publish } from './broker.ts';
import { COLOR, expect, test, unplug } from './fixtures.ts';
import { say } from './texts.ts';

const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));
const status = (page: Page) => page.getByText(say('integration_status_connected'), { exact: true });
const gone = (page: Page) =>
	page.getByRole('heading', { name: say('integration_connection_none', { address: 'mosquitto' }) });

/** Takes a service away for five seconds, while the UI says so. */
async function cut(page: Page, service: string) {
	const plugIn = unplug(service);
	try {
		// News that comes while the page is open is a message at first.
		await page.getByRole('button', { name: say('action_show'), exact: true }).click();
		await expect(gone(page)).toBeVisible();
		await wait(5000);
	} finally {
		plugIn(); // the tests after this one need it
	}
	await expect(status(page)).toBeVisible({ timeout: 45_000 });
}

test('MQTT: a message still starts a scene after the broker was gone', async ({
	page,
	ledfx,
	wall
}) => {
	const shelf = await ledfx.addShelf();
	await ledfx.addScene('Evening', shelf, '#00ff00');
	await connectToBroker(page, 'mqtt', { topic: 'ledfx' });
	await cut(page, 'mosquitto');
	publish('Evening');
	await wall.becomes('ddp', 50, '#00ff00');
});

test('Home Assistant still turns a light on after the broker was gone', async ({
	page,
	ledfx,
	wall
}) => {
	const home = new HomeAssistant(`http://localhost:${PORTS['Home Assistant']}`);
	await home.logIn();
	await ledfx.addShelf();
	await connectToBroker(page, 'mqtt_hass');
	const shelf = async () =>
		(await home.states()).find(
			({ entity_id, attributes, state }) =>
				entity_id.startsWith('light.') &&
				attributes.friendly_name?.endsWith('Shelf') &&
				state !== 'unavailable'
		)?.entity_id;
	// Home Assistant may still be on its way back to the broker after the test before this one.
	await expect.poll(shelf, { timeout: 45_000 }).toBeDefined();
	// The broker keeps nothing over a restart here: LedFx has to say again what there is.
	await cut(page, 'mosquitto');
	await expect.poll(shelf, { timeout: 45_000 }).toBeDefined();
	const entity_id = await shelf();
	await expect(async () => {
		await home.act('light', 'turn_on', { entity_id, rgb_color: [255, 0, 0] });
		await wall.becomes('ddp', 50, '#ff0000');
	}).toPass({ timeout: 30_000 });
});

const SERVER = 'test-bed';

test('a chosen Sendspin server that is added again is heard', async ({ ledfx }) => {
	const add = () => ledfx.addSendspin(SERVER, 'ws://sendspin:8927/sendspin');
	const audio = () => ledfx.call('GET', '/api/v2/audio/devices');
	const { id } = await add();
	const { items } = await audio();
	const chosen = items.find(({ name }: { name: string }) => name === SERVER);
	await ledfx.call('PATCH', '/api/v2/config', { audio: { audio_device_id: chosen.id } });
	await ledfx.setEffect(await ledfx.addShelf(), 'energy', {});
	await expect.poll(async () => (await audio()).state).toBe('running');
	await ledfx.call('DELETE', `/api/v2/sendspin-servers/${id}`);
	await expect.poll(async () => (await audio()).state).toBe('idle');
	await add();
	await expect.poll(async () => (await audio()).state).toBe('running');
});

test('a Sendspin server is heard again after it was gone', async ({ page, ledfx }) => {
	await ledfx.addSendspin(SERVER, 'ws://sendspin:8927/sendspin');
	await page.goto('/#/audio');
	await page.getByRole('radio', { name: SERVER }).check();
	await ledfx.setEffect(await ledfx.addShelf(), 'energy', {});
	const hears = page.getByRole('region', { name: say('audio_hears') }).getByRole('status');
	await expect(hears).toContainText(say('spectrum_sound'), { timeout: 20_000 });
	const plugIn = unplug('sendspin');
	try {
		await expect(hears).not.toContainText(say('spectrum_sound'));
		await wait(5000);
	} finally {
		plugIn();
	}
	await expect(hears).toContainText(say('spectrum_sound'), { timeout: 60_000 });
});

test('LedFx does after a restart what it did before', async ({ page, ledfx, wall }) => {
	const shelf = await ledfx.addShelf();
	const off = await ledfx.addDevice('dummy', { name: 'Off', pixel_count: 10 });
	await ledfx.setEffect(off, 'single_color', { ...COLOR, color: '#0000ff' });
	await ledfx.setOn(off, false);
	const evening = await ledfx.addScene('Evening', shelf, '#00ff00');
	await connectToBroker(page, 'mqtt', { topic: 'ledfx' });
	await ledfx.activateScene(evening.id);
	await wall.becomes('ddp', 50, '#00ff00');

	await ledfx.restartBy(() => ledfx.call('POST', '/api/v2/system/restart', {}));
	await wall.clear();
	await wall.becomes('ddp', 50, '#00ff00');
	expect((await ledfx.light(off)).active).toBe(false);
	await expect(status(page)).toBeVisible({ timeout: 45_000 }); // the page got over it too
	const [scene] = await ledfx.call('GET', '/api/v2/scenes');
	expect(scene).toMatchObject({ name: 'Evening', active: true });
});

test('a device says why it is offline, and no more once it is back', async ({
	page,
	ledfx,
	wall
}) => {
	const id = await ledfx.addDevice('nanoleaf', {
		name: 'Panel',
		ip_address: 'wall',
		sync_mode: 'TCP'
	});
	await ledfx.setEffect(id, 'rainbow', {});
	await expect.poll(async () => (await wall.pixels('nanoleaf')).length).toBe(9);
	const { device_id } = await ledfx.light(id);
	await page.goto(`/#/devices/${device_id}`);
	const why = page.getByText(say('device_tries_again'));
	await expect(why).toBeHidden();
	const plugIn = unplug('wall');
	try {
		await page
			.getByRole('button', { name: say('action_show'), exact: true })
			.click({ timeout: 30_000 });
		await expect(why).toBeVisible();
	} finally {
		plugIn();
		await wall.isBack();
	}
	await expect(why).toBeHidden({ timeout: 30_000 });
});
