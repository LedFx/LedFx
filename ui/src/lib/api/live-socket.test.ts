import { afterEach, beforeEach, expect, expectTypeOf, test, vi } from 'vitest';
import { FakeSockets } from './fake-sockets';
import type { ClientMessages } from './generated/live-messages';
import { ANSWER_MS, LiveSocket, QUIET_MS, type ServerMessage } from './live-socket';

let server: FakeSockets;
let socket: LiveSocket;
beforeEach(() => {
	server = new FakeSockets();
	socket = new LiveSocket(server);
});
afterEach(() => {
	socket.close();
	vi.useRealTimers();
	vi.restoreAllMocks();
});
const say = (message: ServerMessage) => server.latest.receive(message);
const onMessage = () => {};
const preview = { type: 'subscribe_virtual_preview', virtual_id: 'vrt_x' } as const;
const rates = { type: 'subscribe_virtual_diagnostics', virtual_id: 'vrt_x' } as const;

const measured: ServerMessage = {
	type: 'virtual_diagnostics',
	id: 2,
	fps: 60,
	target_fps: 60,
	sends_frames: true,
	render_ms_average: 1,
	render_ms_min: 1,
	render_ms_max: 2,
	longest_gap_ms: 17,
	late_ms_average: 0,
	late_ms_max: 1,
	slow_lane: false,
	devices: []
};
const problem = { type: 'about:blank', title: 'No', status: 404, detail: 'No', instance: '/' };

test('opens everything when it is connected, and again after a reconnect', () => {
	vi.useFakeTimers();
	socket.open(preview, { onMessage });
	socket.open(rates, { onMessage })();
	socket.connect();
	server.latest.accept();
	expect(server.latest.sent).toEqual([{ id: 1, ...preview }]);
	server.latest.close();
	vi.runAllTimers();
	server.latest.accept();
	expect(server.opened).toHaveLength(2);
	expect(server.latest.sent).toEqual([{ id: 1, ...preview }]);
	vi.useRealTimers();
});

test('gives a message to the one that opened it, until that is closed', () => {
	const [first, second] = [vi.fn(), vi.fn()];
	socket.open(rates, { onMessage: first });
	const close = socket.open(rates, { onMessage: second });
	socket.connect();
	server.latest.accept();
	say(measured);
	expect(first).not.toHaveBeenCalled();
	expect(second).toHaveBeenCalledOnce();
	close();
	close();
	expect(server.latest.sent.slice(2)).toEqual([{ id: 2, type: 'close' }]);
	say(measured);
	expect(second).toHaveBeenCalledOnce();
});

test('gives a binary message to the one that its header names', () => {
	const [first, second] = [vi.fn(), vi.fn()];
	socket.open(preview, { onMessage: first });
	socket.open(preview, { onMessage: second });
	socket.connect();
	server.latest.accept();
	const { buffer } = new Uint8Array([1, 0, 1, 0, 1, 0, 0, 0, 2, 0, 0, 0, 9, 9, 9]);
	server.latest.onmessage?.({ data: buffer });
	server.latest.onmessage?.({ data: new ArrayBuffer(3) });
	expect(first).not.toHaveBeenCalled();
	expect(second).toHaveBeenCalledExactlyOnceWith(buffer);
});

test('says when LedFx has answered, also when it refuses', () => {
	const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
	const [taken, refused] = [vi.fn(), vi.fn()];
	socket.open(preview, { onMessage, onAnswer: taken });
	socket.open(preview, { onMessage, onAnswer: refused });
	socket.connect();
	server.latest.accept();
	say({ type: 'hello', client_id: 'x', api_version: '2.0.0' });
	expect(taken).not.toHaveBeenCalled();
	say({ type: 'ok', id: 1, fps: 30 });
	expect(taken).toHaveBeenCalledOnce();
	expect(refused).not.toHaveBeenCalled();
	say({ type: 'error', id: 2, problem });
	expect(refused).toHaveBeenCalledOnce();
	expect(warn).toHaveBeenCalledOnce();
	warn.mockRestore();
});

test('ignores what it does not know, and what was not asked for', () => {
	const listener = vi.fn();
	socket.open(rates, { onMessage: listener });
	socket.connect();
	server.latest.accept();
	server.latest.receive({ type: 'of a later version', id: 1 });
	say({ type: 'changes', id: 1, changes: [] });
	server.latest.onmessage?.({
		data: new Uint8Array([1, 0, 1, 0, 1, 0, 0, 0, 1, 0, 0, 0, 9, 9, 9]).buffer
	});
	expect(listener).not.toHaveBeenCalled();
});

test('what comes has the type that the spec gives it', () => {
	socket.open(rates, {
		onMessage: (message) =>
			expectTypeOf(message).toEqualTypeOf<Extract<ServerMessage, { type: 'virtual_diagnostics' }>>()
	});
	socket.open(preview, {
		onMessage: (message) => expectTypeOf(message).toEqualTypeOf<ArrayBuffer>()
	});
	// @ts-expect-error: a preview is of a light
	socket.open({ type: 'subscribe_virtual_preview' }, { onMessage });
	// @ts-expect-error: that opens nothing
	const closes = () => socket.open({ type: 'close' }, { onMessage });
	expectTypeOf(closes).toBeFunction();
	expectTypeOf<ClientMessages['close']>().toEqualTypeOf<{ id: number; type: 'close' }>();
});

/** A connection that is open, with fake timers. */
function opened() {
	vi.useFakeTimers();
	socket.connect();
	server.latest.accept();
	return server.latest;
}
const asked = { id: 1, type: 'close' };
const hide = (hidden: boolean) => {
	vi.spyOn(document, 'hidden', 'get').mockReturnValue(hidden);
	document.dispatchEvent(new Event('visibilitychange'));
};

test('asks after a silence, and is content with an answer', () => {
	const first = opened();
	vi.advanceTimersByTime(QUIET_MS - 1);
	expect(first.sent).toEqual([]);
	vi.advanceTimersByTime(1);
	expect(first.sent).toEqual([asked]);
	say({ type: 'ok', id: 1, fps: null });
	vi.advanceTimersByTime(QUIET_MS - 1);
	expect(server.opened).toHaveLength(1);
	vi.advanceTimersByTime(1);
	expect(first.sent).toEqual([asked, { id: 2, type: 'close' }]);
});

test('asks nothing while messages come', () => {
	const first = opened();
	for (let at = 0; at < 3; at++) {
		vi.advanceTimersByTime(QUIET_MS - 1000);
		say({ type: 'hello', client_id: 'x', api_version: '2.0.0' });
	}
	expect(first.sent).toEqual([]);
});

test('drops a connection that does not answer, and connects again', () => {
	const onLost = vi.fn();
	socket = new LiveSocket({ url: server.url, open: server.open, onLost });
	const dead = opened();
	dead.close = () => {}; // a dead one tells of its close long after, if ever
	vi.advanceTimersByTime(QUIET_MS + ANSWER_MS - 1);
	expect(onLost).not.toHaveBeenCalled();
	vi.advanceTimersByTime(1);
	expect(onLost).toHaveBeenCalledOnce();
	vi.advanceTimersByTime(1000);
	expect(server.opened).toHaveLength(2);
	dead.onclose?.();
	expect(onLost).toHaveBeenCalledOnce();
});

test('asks at once when the page shows again, or the browser is online', () => {
	const first = opened();
	hide(true);
	vi.advanceTimersByTime(QUIET_MS * 3);
	expect(first.sent).toEqual([]);
	expect(vi.getTimerCount()).toBe(0);
	hide(false);
	expect(first.sent).toEqual([asked]);
	say({ type: 'ok', id: 1, fps: null });
	window.dispatchEvent(new Event('online'));
	expect(first.sent).toEqual([asked, { id: 2, type: 'close' }]);
});
