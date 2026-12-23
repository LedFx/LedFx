// Lights that lose their power, their web server or some of their LEDs while they show something.
import { longestGap, rateOf } from './frames.ts';
import { COLOUR, expect, type LedFx, test, unplug, type Wall } from './fixtures.ts';

/** What each may take, from the plug being in again to its first picture, with its own start. */
const BACK_WITHIN_MS = 10_000;

/** Those that only send, and those that have to ask for a session, which goes with the power. */
const DEVICES: {
	type: string;
	light: string;
	config?: object;
	how?: string;
	/** How long it has no power. */
	offS?: number;
}[] = [
	{ type: 'ddp', light: 'ddp', config: { pixel_count: 50 } },
	{ type: 'wled', light: 'ddp' },
	{ type: 'nanoleaf', light: 'nanoleaf', config: { sync_mode: 'TCP' }, how: 'TCP' },
	// LedFx opens it again after two of its questions, 5 s apart, go unanswered: else it takes it for
	// one that another app took over. The wall's panel answers as soon as it has power again, and a
	// real one takes longer to start and join the Wi-Fi.
	{ type: 'nanoleaf', light: 'nanoleaf', config: { sync_mode: 'UDP' }, how: 'UDP', offS: 12 },
	{ type: 'twinkly_squares', light: 'twinkly', config: { panel_count: 5 } },
	{ type: 'zengee', light: 'zengge', config: { pixel_count: 1 } },
	{ type: 'hue', light: 'hue', config: { group_name: 'Testbed' } }
];

test.beforeEach(({ ledfx, wall }) => void [ledfx, wall]);
// What a test did to the wall is gone with a restart, as nothing of it is stored. So is what it counted.
test.afterEach(async ({ wall }) => {
	try {
		await wall.expectNoneMalformed();
	} finally {
		unplug('wall')();
		await wall.isBack();
	}
});

/** A light that sends all the time, so that each picture that doesn't come can be told. */
async function addMoving(ledfx: LedFx, type: string, config: Record<string, unknown>) {
	const id = await ledfx.addDevice(type, { name: 'On the wall', ip_address: 'wall', ...config });
	await ledfx.setEffect(id, 'rainbow', { speed: 5 });
	return id;
}

/** Waits until pictures come, and says how many a second. */
async function flow(wall: Wall, light: string) {
	await expect.poll(async () => (await wall.pixels(light)).length).toBeGreaterThan(0);
	return rateOf(await wall.record(light, 3));
}

for (const { type, light, config, how, offS = 5 } of DEVICES) {
	const what = [type, how, offS === 5 ? undefined : `${offS} s`].filter(Boolean).join(', ');
	test(`${what}: goes on after a power cut, as fast as before`, async ({ ledfx, wall }) => {
		test.setTimeout(30_000 + offS * 1000);
		await addMoving(ledfx, type, { ...config });
		const before = await flow(wall, light);
		expect(before).toBeGreaterThan(1);

		const plugIn = unplug('wall');
		await new Promise((done) => setTimeout(done, offS * 1000));
		const inAtMs = plugIn();
		await wall.isBack();
		const after = await flow(wall, light);
		const { firstAtMs } = (await wall.lights()).find(({ name }) => name === light)!;
		console.log(
			`  ${type} ${how ?? ''}: back in ${Math.round(firstAtMs - inAtMs)} ms, ${before.toFixed(1)} and then ${after.toFixed(1)} pictures a second`
		);
		expect(firstAtMs - inAtMs).toBeLessThan(BACK_WITHIN_MS);
		expect(after).toBeGreaterThan(before * 0.9);
	});
}

test('a WLED whose web server hangs up still gets its pictures', async ({ ledfx, wall }) => {
	const id = await addMoving(ledfx, 'wled', {});
	await flow(wall, 'ddp');
	await wall.setWledAnswers(false);
	expect(longestGap(await wall.record('ddp', 8))).toBeLessThan(1000);
	await wall.setWledAnswers(true);
	expect((await ledfx.light(id)).active).toBe(true);
});

test('a WLED that is given more LEDs fills them all', async ({ ledfx, wall }) => {
	const id = await ledfx.addDevice('wled', { name: 'On the wall', ip_address: 'wall' });
	await ledfx.setEffect(id, 'single_color', { ...COLOUR, color: '#00ff00' });
	await wall.becomes('ddp', 100, '#00ff00');
	wall.tellWled('/json/cfg', {
		hw: {
			led: {
				ins: [
					{ start: 0, len: 100 },
					{ start: 100, len: 60 }
				]
			}
		}
	});
	await wall.becomes('ddp', 160, '#00ff00');
	expect((await ledfx.light(id)).pixel_count).toBe(160);
});
