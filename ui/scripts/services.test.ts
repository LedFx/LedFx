// @vitest-environment node
import { once } from 'node:events';
import { expect, test } from 'vitest';
import { WebSocket } from 'ws';
import { startQlc } from './services.ts';

test('the QLC+ stand-in answers a ping and goes on listening, until it is stopped', async () => {
	const qlc = await startQlc([]);
	const socket = new WebSocket(`ws://127.0.0.1:${qlc.port}/qlcplusWS`);
	await once(socket, 'open');
	// LedFx pings every 10 s, and drops who doesn't answer.
	socket.ping();
	await once(socket, 'pong');
	socket.send('3|255');
	socket.send('7|128');
	await expect.poll(() => qlc.received).toEqual(['3|255', '7|128']);
	const closed = once(socket, 'close');
	qlc.stop();
	await closed;
});
