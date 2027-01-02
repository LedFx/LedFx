import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { FakeSockets } from './fake-sockets';
import { BINARY_KINDS, BINARY_LAYOUTS } from './generated/live-messages';
import { Live } from './live';
import type { IntegrationId } from './types';
import * as jobs from './v2/jobs';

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

test('gives what a draft hears: a hit once, also when it came between two messages', () => {
	const came = vi.fn();
	live.onSignals('drf_1', came);
	const id = opened();
	const hear = (bass: number, kick: number) =>
		server.latest.receive({ type: 'sound_signals', id, levels: { bass }, hits: { kick } });
	hear(0.2, 7);
	hear(0.5, 9);
	hear(0.4, 9);
	expect(came.mock.calls).toEqual([
		[{ levels: { bass: 0.2 }, hits: new Set() }],
		[{ levels: { bass: 0.5 }, hits: new Set(['kick']) }],
		[{ levels: { bass: 0.4 }, hits: new Set() }]
	]);
});

test('gives how loud the sound is, and that LedFx hears nothing', () => {
	const came = vi.fn();
	const stop = live.onSoundLevel(came);
	const id = opened();
	for (const level of [0.42, null]) server.latest.receive({ type: 'audio_level', id, level });
	expect(came.mock.calls).toEqual([[0.42], [null]]);
	stop();
	expect(server.latest.sent.at(-1)).toEqual({ id, type: 'close' });
});

test('gives the part of the song', () => {
	const came = vi.fn();
	const stop = live.onSongPart(came);
	const id = opened();
	for (const part of ['normal', 'drop', null])
		server.latest.receive({ type: 'song_part', id, part });
	expect(came.mock.calls).toEqual([['normal'], ['drop'], [null]]);
	stop();
	expect(server.latest.sent.at(-1)).toEqual({ id, type: 'close' });
});

test('asks to hear of jobs, and passes their notices to who follows them', async () => {
	const changes = server.latest.sent.find(({ type }) => type === 'subscribe_changes')!;
	expect(changes.resources).toContain('job');
	const jobChanged = vi.spyOn(jobs, 'jobChanged');
	server.latest.receive({
		type: 'changes',
		id: changes.id,
		changes: [{ resource: 'job', id: 'job_1', change: 'changed' }]
	});
	expect(jobChanged).toHaveBeenCalledExactlyOnceWith('job_1');
});

test('gives what a lighting desk sends, by universe', () => {
	const came = vi.fn();
	const stop = live.onDmx('int_1' as IntegrationId, came);
	const id = opened();
	server.latest.receive({ type: 'dmx', id, universes: [{ universe: 3, values: [1] }] });
	expect(came).toHaveBeenCalledExactlyOnceWith({ 3: [1] });
	stop();
	expect(server.latest.sent.at(-1)).toEqual({ id, type: 'close' });
});

test('gives the OSC messages that come', () => {
	const came = vi.fn();
	const stop = live.onOsc('int_1' as IntegrationId, came);
	const id = opened();
	const port = { listens: true, why_not: null };
	const counts = { unreadable: 0, left_out: 0, tcp_without_frames: false };
	server.latest.receive({
		type: 'osc',
		id,
		osc: { udp: port, tcp: port, messages: [], ...counts }
	});
	expect(came).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ messages: [] }));
	stop();
	expect(server.latest.sent.at(-1)).toEqual({ id, type: 'close' });
});
