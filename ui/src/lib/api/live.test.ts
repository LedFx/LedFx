import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { FakeSockets } from './fake-sockets';
import { BINARY_KINDS, BINARY_LAYOUTS } from './generated/live-messages';
import { Live } from './live';

let server: FakeSockets;
let live: Live;
beforeEach(() => {
	server = new FakeSockets();
	vi.stubGlobal(
		'WebSocket',
		vi.fn(function () {
			return server.open();
		})
	);
	live = new Live({ onStatus: () => {}, onReady: () => {} });
	live.connect();
	server.latest.accept();
});
afterEach(() => {
	vi.unstubAllGlobals();
	vi.useRealTimers();
});
/** The id of the message that opened something last. */
const opened = () => server.latest.sent.at(-1)!.id as number;

test('gives the log in batches, and no line twice after a reconnect', () => {
	vi.useFakeTimers();
	const came = vi.fn();
	live.onLog(came);
	const id = opened();
	const lines = (...seconds: number[]) =>
		seconds.map((second) => ({
			time: new Date(second * 1000).toISOString(),
			level: 'info',
			source: 'ledfx.core',
			text: `At ${second}`
		}));
	const write = (missed: number, ...seconds: number[]) =>
		server.latest.receive({ type: 'log', id, lines: lines(...seconds), missed });

	server.latest.receive({ type: 'ok', id, fps: null });
	write(0, 1, 2);
	write(3, 2, 6); // another one of the same moment
	server.latest.close();
	vi.runOnlyPendingTimers();
	server.latest.accept();
	server.latest.receive({ type: 'ok', id, fps: null });
	write(0, 2, 6);
	write(0, 6, 7);
	expect(came.mock.calls).toEqual([
		[lines(1, 2), 0],
		[lines(2, 6), 3],
		[lines(7), 0]
	]);
});

test('gives how loud each band is', () => {
	const came = vi.fn();
	const stop = live.onSpectrum(came);
	const id = opened();
	const { kind, id: idAt, data } = BINARY_LAYOUTS.SpectrumFrame;
	const frame = new ArrayBuffer(data + 8);
	const view = new DataView(frame);
	view.setUint8(kind, BINARY_KINDS.SpectrumFrame);
	view.setUint32(idAt, id, true);
	view.setFloat32(data, 0.5, true);
	view.setFloat32(data + 4, 1, true);
	server.latest.receive({ type: 'spectrum_bands', id, frequencies_hz: [100, 1000] });
	server.latest.onmessage?.({ data: frame });
	expect(came.mock.calls).toEqual([[[0.5, 1]]]);
	stop();
	expect(server.latest.sent.at(-1)).toEqual({ id, type: 'close' });
});
