import { flushSync } from 'svelte';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { api } from '$lib/api/client';
import { ApiError } from '$lib/api/errors';
import { GAP, type DeviceId, type Segment } from '$lib/api/types';
import { LedPointer } from './led-pointer.svelte';

vi.mock('$lib/api/client', () => ({ api: { showPattern: vi.fn(), endPattern: vi.fn() } }));
const show = vi.mocked(api.showPattern);
const end = vi.mocked(api.endPattern);

const STRIP = 'strip' as DeviceId;
const PANEL = 'panel' as DeviceId;
const part = (device_id: Segment['device_id'], start: number, end: number): Segment => ({
	device_id,
	start,
	end,
	invert: false
});
const PARTS = [part(STRIP, 0, 4), part(GAP, 0, 9), part(PANEL, 0, 99), part(STRIP, 5, 30)];

let pointer: LedPointer;
let leave: () => void;
/** Lets what was asked for be sent. */
const settle = async () => {
	flushSync();
	await vi.advanceTimersByTimeAsync(0);
};

beforeEach(() => {
	vi.useFakeTimers();
	show.mockReset().mockResolvedValue();
	end.mockReset().mockResolvedValue();
	leave = $effect.root(() => {
		pointer = new LedPointer(
			() => PARTS,
			() => 20
		);
	});
});
afterEach(() => {
	leave();
	vi.useRealTimers();
});

test('each device shows its parts, up to its last LED, and no gap', async () => {
	await settle();
	expect(show).not.toHaveBeenCalled();
	pointer.on = true;
	await settle();
	expect(show.mock.calls.map(([id, parts]) => [id, parts.map((p) => [p.start, p.end])])).toEqual([
		[
			STRIP,
			[
				[0, 4],
				[5, 19]
			]
		],
		[PANEL, [[0, 19]]]
	]);
});

test('only the device where something changes is told, and one LED can shine alone', async () => {
	pointer.on = true;
	await settle();
	show.mockClear();
	pointer.show(part(STRIP, 3, 3));
	await settle();
	expect(show.mock.calls.map(([id, parts]) => [id, parts.at(-1)])).toEqual([
		[STRIP, { start: 3, end: 3, color: '#ffffff' }]
	]);
	show.mockClear();
	pointer.showAlone(part(STRIP, 3, 3));
	await settle();
	expect(show.mock.calls.map(([id, parts]) => [id, parts.length])).toEqual([
		[STRIP, 1],
		[PANEL, 0]
	]);
});

test('it goes on for as long as it is on, and then ends', async () => {
	pointer.on = true;
	await settle();
	show.mockClear();
	await vi.advanceTimersByTimeAsync(45_000);
	expect(show).toHaveBeenCalledTimes(4); // both devices, twice in less than a minute
	pointer.on = false;
	await settle();
	expect(end.mock.calls).toEqual([[STRIP], [PANEL]]);
	show.mockClear();
	await vi.advanceTimersByTimeAsync(60_000);
	expect(show).not.toHaveBeenCalled();
});

test('it ends with its component, also while LedFx is still at it', async () => {
	let answer = () => {};
	show.mockReturnValue(new Promise((done) => (answer = done)));
	pointer.on = true;
	await settle();
	leave();
	await settle();
	expect(end).not.toHaveBeenCalled(); // it could overtake
	answer();
	await settle();
	expect(end).toHaveBeenCalledTimes(2);
});

test('an offline device is asked once, and without any other it turns itself off', async () => {
	const offline = new ApiError(503, 'It is offline.');
	show.mockImplementation(async (id) => {
		if (id === STRIP) throw offline;
	});
	pointer.on = true;
	await settle();
	expect(pointer.on).toBe(true);
	await vi.advanceTimersByTimeAsync(20_000);
	expect(show.mock.calls.filter(([id]) => id === STRIP)).toHaveLength(1);

	show.mockRejectedValue(offline);
	pointer.on = false;
	await settle();
	pointer.on = true;
	await settle();
	expect(pointer.on).toBe(false);
});
