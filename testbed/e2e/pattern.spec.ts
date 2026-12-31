// A device's test pattern: single LEDs that shine to find out where they are.
import { COUNT, DEVICES } from './devices.ts';
import { COLOR, expect, type LedFx, test } from './fixtures.ts';
import { longestGap } from './frames.ts';
import { say } from './texts.ts';

const show = (ledfx: LedFx, device: string, parts: object[], duration_s = 60) =>
	ledfx.call('PUT', `/api/v2/devices/${device}/test-pattern`, { parts, duration_s });
const end = (ledfx: LedFx, device: string) =>
	ledfx.call('DELETE', `/api/v2/devices/${device}/test-pattern`);
const deviceOf = async (ledfx: LedFx, light: string) => (await ledfx.light(light)).device_id;

for (const { light, type, config, how, count = COUNT, saysCount } of DEVICES) {
	test(`${type}${how ? `, ${how}` : ''}: shines without a light that is on`, async ({
		ledfx,
		wall
	}) => {
		const pixel_count = saysCount ? undefined : count;
		const id = await ledfx.addDevice(type, { name: 'On the wall', pixel_count, ...config });
		const device = await deviceOf(ledfx, id);
		await show(ledfx, device, [{ start: 0, end: count - 1, color: '#00ff00' }]);
		await wall.becomes(light, count, '#00ff00');
		if (count > 1) {
			await show(ledfx, device, [{ start: count - 1, end: count - 1, color: '#ff0000' }]);
			await wall.shows(light, [
				[count - 1, '#000000'],
				[1, '#ff0000']
			]);
		}
		await end(ledfx, device);
		await wall.goesSilent(light);
		expect((await ledfx.light(id)).active).toBe(false);
	});
}

test('it takes the place of an effect, goes on without a gap, and gives it back', async ({
	ledfx,
	wall
}) => {
	const id = await ledfx.addShelf();
	const device = await deviceOf(ledfx, id);
	await ledfx.setEffect(id, 'single_color', { ...COLOR, color: '#0000ff' });
	await wall.becomes('ddp', 50, '#0000ff');

	const parts = [
		{ start: 0, end: 9, color: '#ff0000' },
		{ start: 4, end: 4, color: '#ffffff' } // covers the one before
	];
	const shown: [number, string][] = [
		[4, '#ff0000'],
		[1, '#ffffff'],
		[5, '#ff0000'],
		[40, '#000000']
	];
	await show(ledfx, device, parts, 2);
	await wall.shows('ddp', shown);
	const recording = wall.record('ddp', 4);
	for (let i = 0; i < 3; i++) {
		await new Promise((done) => setTimeout(done, 1000));
		await show(ledfx, device, parts, 2);
	}
	const seen = await recording;
	expect(seen.frames.every(({ rgb }) => rgb[0] === 255 && rgb[2] === 0)).toBe(true);
	expect(longestGap(seen)).toBeLessThan(1000);

	// Nobody asks for more: the effect is back by itself.
	await wall.becomes('ddp', 50, '#0000ff');
});

test('it shows while the lights are off or paused, and as bright as the lights are', async ({
	ledfx,
	wall
}) => {
	const id = await ledfx.addShelf();
	const device = await deviceOf(ledfx, id);
	await ledfx.call('PATCH', '/api/v2/system', { lights_off: true });
	try {
		await show(ledfx, device, [{ start: 0, end: 49, color: '#ffffff' }]);
		await wall.becomes('ddp', 50, '#ffffff');
		await ledfx.call('PATCH', '/api/v2/system', { lights_off: false, sending_paused: true });
		await show(ledfx, device, [{ start: 0, end: 49, color: '#ff0000' }]);
		await wall.becomes('ddp', 50, '#ff0000');
		await show(ledfx, device, [{ start: 0, end: 49, color: '#ffffff' }]);
		await wall.becomes('ddp', 50, '#ffffff');
		await ledfx.call('PATCH', '/api/v2/config', { global_brightness: 0.5 });
		// Half of 255, whichever way it is rounded.
		const red = async () => parseInt((await wall.pixels('ddp'))[0]!.slice(1, 3), 16);
		await expect.poll(async () => Math.abs((await red()) - 127.5)).toBeLessThan(2);
	} finally {
		await ledfx.call('PATCH', '/api/v2/config', { global_brightness: 1 });
		await ledfx.call('PATCH', '/api/v2/system', { lights_off: false, sending_paused: false });
	}
});

test('the UI finds the wiring on the LEDs themselves', async ({ page, ledfx, wall }) => {
	const id = await ledfx.addDevice('ddp', { name: 'Panel', ip_address: 'wall', pixel_count: 64 });
	await ledfx.setEffect(id, 'single_color', { ...COLOR, color: '#0000ff' });
	await wall.becomes('ddp', 64, '#0000ff');
	await page.goto(`/#/light-layout/${id}`);
	const form = page.getByRole('form', { name: say('shared_led_places') });
	await form.getByRole('spinbutton', { name: say('layout_block_across') }).fill('8');
	await form.getByRole('spinbutton', { name: say('layout_block_across') }).press('Tab');
	await expect(form.getByRole('spinbutton', { name: say('layout_block_down') })).toHaveValue('8');
	await form.getByRole('button', { name: say('layout_block_find') }).click();
	await wall.shows('ddp', [
		[1, '#ffffff'],
		[63, '#000000']
	]);
	await form.getByRole('button', { name: say('find_wiring_at_top_left') }).click();
	await wall.shows('ddp', [
		[8, '#ffffff'],
		[56, '#000000']
	]);
	await form.getByRole('button', { name: say('find_wiring_across'), exact: true }).click();
	await wall.shows('ddp', [
		[8, '#000000'],
		[1, '#ffffff'],
		[55, '#000000']
	]);
	await page.goto('/#/');
	await page
		.getByRole('dialog')
		.getByRole('button', { name: say('leave_dialog_leave') })
		.click();
	await wall.becomes('ddp', 64, '#0000ff');
});
