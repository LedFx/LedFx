import { COUNT, DEVICES } from './devices.ts';
import { COLOUR, expect, inside, isRunning, test } from './fixtures.ts';

for (const { light, type, config, how, count = COUNT, saysCount } of DEVICES) {
	test(`${type}${how ? `, ${how}` : ''}: each pixel gets its colour, until the light is off`, async ({
		ledfx,
		wall
	}) => {
		const pixel_count = saysCount ? undefined : count;
		const id = await ledfx.addDevice(type, { name: 'On the wall', pixel_count, ...config });
		await ledfx.setEffect(id, 'single_color', { ...COLOUR, color: '#ff0000' });
		await wall.becomes(light, count, '#ff0000');
		await ledfx.setEffect(id, 'single_color', { ...COLOUR, color: '#0000ff' });
		await wall.becomes(light, count, '#0000ff');
		await ledfx.setOn(id, false);
		await wall.goesSilent(light);

		const first = Math.floor(count / 3);
		if (first === 0) return;
		await ledfx.addHalves(id, first, count);
		await wall.shows(light, [
			[first, '#ff0000'],
			[count - first, '#0000ff']
		]);
	});
}

// Off, a light keeps its last colour until the device goes back to its own.
test('a light goes dark when it is turned off, if LedFx is set to do so', async ({
	ledfx,
	wall
}) => {
	await ledfx.call('PATCH', '/api/v2/config', { flush_on_deactivate: true });
	try {
		const id = await ledfx.addDevice('ddp', {
			name: 'Wall',
			ip_address: 'wall',
			pixel_count: COUNT
		});
		await ledfx.setEffect(id, 'single_color', { ...COLOUR, color: '#ff0000' });
		await wall.becomes('ddp', COUNT, '#ff0000');
		await ledfx.setOn(id, false);
		await wall.becomes('ddp', COUNT, '#000000');
	} finally {
		await ledfx.call('PATCH', '/api/v2/config', { flush_on_deactivate: false });
	}
});

test('Adalight: a colour goes out at the serial port', async ({ ledfx, wall }) => {
	const [{ id: com_port }] = await ledfx.call('GET', '/api/v2/serial-ports');
	const id = await ledfx.addDevice('adalight', {
		name: 'At the port',
		com_port,
		pixel_count: COUNT
	});
	await ledfx.setEffect(id, 'single_color', { ...COLOUR, color: '#ff0000' });
	await wall.becomes('adalight', COUNT, '#ff0000');
	await ledfx.setEffect(id, 'single_color', { ...COLOUR, color: '#0000ff' });
	await wall.becomes('adalight', COUNT, '#0000ff');
});

test('LIFX: a strip shows the colour', async ({ ledfx }) => {
	const zones = () => {
		const script =
			"import urllib.request as r; print(r.urlopen('http://lifx:8080/api/devices').read().decode())";
		const answer = JSON.parse(inside('ledfx', ['python3', '-c', script]));
		const [{ zone_colors }] = answer.devices ?? answer;
		return new Set(
			zone_colors.map(({ hue, brightness }: Record<string, number>) => `${hue} ${brightness}`)
		);
	};
	const id = await ledfx.addDevice('lifx', { name: 'Strip', ip_address: 'lifx' });
	await ledfx.setEffect(id, 'single_color', { ...COLOUR, color: '#ff0000' });
	await expect.poll(zones).toEqual(new Set(['0 65535']));
	await ledfx.setEffect(id, 'single_color', { ...COLOUR, color: '#0000ff' });
	await expect.poll(zones).toEqual(new Set([`${Math.floor((65535 * 2) / 3)} 65535`]));
});

test('OpenRGB: a keyboard shows the colour', async ({ ledfx }) => {
	const keys = (): string[] => {
		const script = `import json; from openrgb import OpenRGBClient
print(json.dumps(['#%02x%02x%02x' % (c.red, c.green, c.blue) for c in OpenRGBClient('openrgb').devices[0].colors]))`;
		return JSON.parse(inside('ledfx', ['/env/bin/python', '-c', script]));
	};
	const pixel_count = keys().length;
	expect(pixel_count).toBeGreaterThan(1);
	const id = await ledfx.addDevice('openrgb', {
		name: 'Keyboard',
		ip_address: 'openrgb',
		pixel_count
	});
	for (const color of ['#ff0000', '#0000ff']) {
		await ledfx.setEffect(id, 'single_color', { ...COLOUR, color });
		await expect.poll(() => [...new Set(keys())]).toEqual([color]);
	}
});

test('WLED’s own firmware says what it is, and passes the colour on to the wall', async ({
	ledfx,
	wall
}) => {
	test.skip(!isRunning('wled'), 'It runs after "npm run up -- wled".');
	const says = () => {
		const script =
			"import urllib.request as r; print(r.urlopen('http://wled.local/json/info', timeout=5).read().decode())";
		try {
			return JSON.parse(inside('ledfx', ['python3', '-c', script])).name;
		} catch {
			return undefined; // it is still starting
		}
	};
	await expect.poll(says, { timeout: 60_000 }).toBe('Real WLED');
	const id = await ledfx.addDevice('wled', {
		name: 'Real',
		ip_address: 'wled.local',
		refresh_rate: 20 // at 60, the emulated chip locks up as soon as someone asks it something
	});
	await expect.poll(async () => (await ledfx.light(id)).pixel_count).toBe(100);
	await ledfx.setEffect(id, 'single_color', { ...COLOUR, color: '#ff0000' });
	await wall.becomes('ddp', 100, '#ff0000');
	await ledfx.setEffect(id, 'single_color', { ...COLOUR, color: '#0000ff' });
	await wall.becomes('ddp', 100, '#0000ff');
});
