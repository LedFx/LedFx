// Names that people give, and that a topic, an id or a page could trip over.
import { HomeAssistant } from '../setup/home-assistant.ts';
import { PORTS } from '../testbed.ts';
import { connectToBroker, publish } from './broker.ts';
import { COLOUR, expect, type LedFx, test } from './fixtures.ts';

const NAMES = [
	'Küche 💡',
	'Sofa/left+right #1',
	'<b>Bold</b> "quoted"',
	'東京',
	'…',
	'x'.repeat(200)
];
/** v2 takes names of 128 characters at most, v1 longer ones too. */
const isTooLong = (name: string) => name.length > 128;

/** Gives its light. */
async function addDesk(ledfx: LedFx, name: string): Promise<string> {
	const desk = { type: 'dummy', config: { name, pixel_count: 10 } };
	if (!isTooLong(name)) return ledfx.addDevice(desk.type, desk.config);
	return (await ledfx.call('POST', '/api/devices', desk)).device.own_virtual_id;
}

function addScene(ledfx: LedFx, name: string, light: string, color: string) {
	if (!isTooLong(name)) return ledfx.addScene(name, light, color);
	const effect = { type: 'single_color', config: { ...COLOUR, color } };
	const virtuals = { [light]: { action: 'activate', ...effect } };
	return ledfx.call('POST', '/api/scenes', { name, virtuals });
}

const home = new HomeAssistant(`http://localhost:${PORTS['Home Assistant']}`);

test('lights of any name are in LedFx, in the UI and in Home Assistant', async ({
	page,
	ledfx
}) => {
	await home.logIn();
	const lights: string[] = [];
	for (const name of NAMES) {
		lights.push(await addDesk(ledfx, name));
	}
	expect(new Set(lights).size).toBe(NAMES.length);
	await connectToBroker(page, 'mqtt_hass');
	const there = async () => {
		const states = await home.states();
		return NAMES.filter((name) =>
			states.some(
				({ entity_id, attributes }) =>
					entity_id.startsWith('light.') && attributes.friendly_name?.includes(name)
			)
		);
	};
	await expect.poll(there, { timeout: 30_000 }).toEqual(NAMES);
	await page.goto('/#/');
	for (const name of NAMES) {
		await expect(page.getByRole('link', { name, exact: true })).toBeVisible();
	}
});

test('a message starts a scene of any name', async ({ page, ledfx, wall }) => {
	const shelf = await ledfx.addShelf();
	const colours = ['#ff0000', '#00ff00', '#0000ff', '#ff0000', '#00ff00', '#0000ff'];
	for (const [i, name] of NAMES.entries()) await addScene(ledfx, name, shelf, colours[i]!);
	await connectToBroker(page, 'mqtt', { Topic: 'ledfx' });
	for (const [i, name] of NAMES.entries()) {
		publish(name);
		await wall.becomes('ddp', 50, colours[i]!);
	}
});
