import assert from 'node:assert/strict';
import { once } from 'node:events';
import type { AddressInfo } from 'node:net';
import { test } from 'node:test';
import { Lights } from '../lights.ts';
import { receive } from '../network.ts';
import type { Bridge } from '../protocols/hue.ts';
import { serveWall } from '../web.ts';

test('the page finds a light by its name, and nothing it is asked stops the wall', async (t) => {
	const lights = new Lights();
	lights.show('ddp@127.0.0.20', 0, Uint8Array.of(255, 0, 0));
	const pressed: string[] = [];
	const bridge = { press: () => void pressed.push('press') } as unknown as Bridge;
	const server = serveWall(lights, [], 0, bridge);
	t.after(() => server.close());
	await once(server, 'listening');
	const { port } = server.address() as AddressInfo;
	const ask = (path: string, method = 'GET') =>
		fetch(`http://127.0.0.1:${port}${path}`, { method });

	const light = await ask(`/lights/${encodeURIComponent('ddp@127.0.0.20')}`);
	assert.deepEqual(((await light.json()) as { rgb: string[] }).rgb, ['#ff0000']);
	assert.equal((await ask('/lights/%')).status, 400);
	assert.equal((await ask('/hue/__proto__', 'PUT')).status, 404);
	assert.equal((await ask('/hue/press', 'PUT')).status, 200);
	assert.deepEqual(pressed, ['press']);
});

test('a port that is closed before it is open can be opened again', async () => {
	const port = receive(0, () => {}, { at: '127.0.0.1' });
	const opening = port.open();
	port.close();
	await opening;
	await port.open();
	port.close();
});
