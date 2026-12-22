import assert from 'node:assert/strict';
import { createSocket } from 'node:dgram';
import { once } from 'node:events';
import { test } from 'node:test';
import { Lights } from '../lights.ts';
import { wledDevice } from '../wled-device.ts';
import { identityOf, wledApi } from '../wled.ts';

test('WLED: a matrix, once its 2D settings have panels', () => {
	const answer = wledApi(identityOf(1));
	const get = (path: string) =>
		JSON.parse(JSON.stringify(answer({ method: 'GET', path, headers: {}, body: undefined }).body));
	const tell = (led: object) =>
		answer({ method: 'POST', path: '/json/cfg', headers: {}, body: { hw: { led } } });
	assert.equal('matrix' in get('/json/info').leds, false);
	assert.equal('stopY' in get('/json/state').seg[0], false);

	tell({ ins: [{ len: 256 }], matrix: { mpc: 2, panels: [{ w: 16 }, { y: 8, w: 16 }] } });
	assert.deepEqual(get('/json/info').leds.matrix, { w: 16, h: 16 });
	assert.equal(get('/json/info').leds.count, 256);
	const { start, stop, startY, stopY, len } = get('/json/state').seg[0];
	assert.deepEqual([start, stop, startY, stopY, len], [0, 16, 0, 16, 16]);

	tell({ matrix: { mpc: 1, panels: [{ w: 256, h: 1 }] } }); // a strip is no matrix
	assert.equal('matrix' in get('/json/info').leds, false);
});

/** Only Linux has every address of 127.0.0.0/8. */
const skip = process.platform !== 'linux';

test(
	'WLED: two at the same ports of their own addresses, turned off one by one',
	{ skip },
	async () => {
		const lights = new Lights();
		const ports = { http: 48080, ddp: 44048, wledUdp: 41324, sacn: 45568 };
		const [one, two] = ['127.0.0.20', '127.0.0.21'];
		const at = (address: string, number: number) =>
			wledDevice(lights, identityOf(number, address), address, undefined, ports);
		const [first, second] = [at(one!, 1), at(two!, 2)];
		const macAt = async (address: string) => {
			const answer = await fetch(`http://${address}:${ports.http}/json/info`);
			return ((await answer.json()) as { mac: string }).mac;
		};
		const socket = createSocket('udp4');
		const red = Buffer.from([0x41, 1, 0x0b, 1, 0, 0, 0, 0, 0, 3, 255, 0, 0]);
		const names = () => lights.list().map(({ name }) => name);
		/** Sends to both until the second has shown it. */
		const send = async () => {
			const shown = new Promise<void>((done) => {
				const stop = lights.watch(({ light }) => {
					if (light !== `ddp@${two}`) return;
					stop();
					done();
				});
			});
			for (const address of [one, two]) socket.send(red, ports.ddp, address);
			await shown;
		};
		try {
			await Promise.all([first.setPixels(true), second.setPixels(true)]);
			assert.notEqual(await macAt(one!), await macAt(two!));
			assert.deepEqual(
				first.requests.map(({ method, path }) => [method, path]),
				[['GET', '/json/info']]
			);
			await send();
			assert.deepEqual(names(), [`ddp@${one}`, `ddp@${two}`]);

			await first.setPixels(false);
			await first.setWeb(false);
			await assert.rejects(macAt(one!));
			await macAt(two!);
			await send();
			assert.deepEqual(names(), [`ddp@${two}`]);

			await first.setWeb(true);
			await first.setPixels(true);
			await macAt(one!);
			await send();
			assert.deepEqual(names(), [`ddp@${two}`, `ddp@${one}`]);
		} finally {
			socket.close();
			await once(socket, 'close');
			for (const wled of [first, second]) {
				await wled.setPixels(false);
				await wled.setWeb(false);
			}
		}
	}
);
