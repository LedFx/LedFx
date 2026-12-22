import { expect, test } from 'vitest';
import { GAP, type DeviceId, type Segment } from '$lib/api/types';
import { around, arrange, firstFree, fit, guess, resize, sized, swap, turn } from './change';
import {
	CORNERS,
	fromSegments,
	ledsOf,
	pictureOf,
	sharedLeds,
	SIMPLEST,
	toSegments,
	type Block,
	type Layout
} from './layout';

const A = 'dev_a' as DeviceId;
const B = 'dev_b' as DeviceId;
const COUNTS: Record<string, number> = { [A]: 256, [B]: 64 };
const countOf = (id: DeviceId) => COUNTS[id];

const block = (changes: Partial<Block> = {}): Block => ({
	device: A,
	first: 0,
	x: 0,
	y: 0,
	across: 4,
	down: 2,
	wiring: SIMPLEST,
	marks: {},
	...changes
});
const layout = (blocks: Block[], across = 4, down = 2): Layout => ({ across, down, blocks });
/** As "device start-end", or "device end-start" from last to first. */
const written = (segments: Segment[]) =>
	segments.map(({ device_id, start, end, invert }) =>
		device_id === GAP
			? `gap ${end - start + 1}`
			: `${device_id} ${invert ? `${end}-${start}` : `${start}-${end}`}`
	);
const stored = (it: Layout) => written(toSegments(it, countOf));

test('the wire goes from any corner, along rows or columns, and to and fro', () => {
	const leds = (wiring: Block['wiring']) => ledsOf(block({ wiring })).leds;
	expect(leds(SIMPLEST)).toEqual([0, 1, 2, 3, 4, 5, 6, 7]);
	expect(leds({ corner: 'top-left', along: 'rows', zigzag: true })).toEqual([
		0, 1, 2, 3, 7, 6, 5, 4
	]);
	expect(leds({ corner: 'bottom-right', along: 'columns', zigzag: true })).toEqual([
		6, 5, 2, 1, 7, 4, 3, 0
	]);
	expect(leds({ corner: 'top-right', along: 'columns', zigzag: false })).toEqual([
		6, 4, 2, 0, 7, 5, 3, 1
	]);
});

test('a straight wire is one segment, and one that goes to and fro has one for each row', () => {
	expect(stored(layout([block()]))).toEqual(['dev_a 0-7']);
	expect(stored(layout([block({ wiring: { ...SIMPLEST, zigzag: true } })]))).toEqual([
		'dev_a 0-3',
		'dev_a 7-4'
	]);
});

test('places without an LED become gaps by themselves', () => {
	const two = layout([block({ across: 2 }), block({ device: B, x: 3, across: 1 })]);
	expect(stored(two)).toEqual([
		'dev_a 0-1',
		'gap 1',
		'dev_b 0-0',
		'dev_a 2-3',
		'gap 1',
		'dev_b 1-1'
	]);
});

test('the wire skips a place without an LED, and counts one that stays dark', () => {
	expect(ledsOf(block({ marks: { 1: 'none' } })).leds).toEqual([0, undefined, 1, 2, 3, 4, 5, 6]);
	expect(ledsOf(block({ marks: { 1: 'dark' } })).leds).toEqual([0, undefined, 2, 3, 4, 5, 6, 7]);
});

test('a block that is larger than its device ends where the LEDs do', () => {
	expect(ledsOf(block({ first: 2 }), 8)).toEqual({
		leds: [2, 3, 4, 5, 6, 7, undefined, undefined],
		next: 8
	});
});

test('finds every wiring again', () => {
	for (const corner of CORNERS) {
		for (const along of ['rows', 'columns'] as const) {
			for (const zigzag of [false, true]) {
				const made = block({
					x: 1,
					first: 5,
					across: 5,
					down: 4,
					wiring: { corner, along, zigzag },
					marks: { 7: 'none' }
				});
				const { blocks } = fromSegments(toSegments(layout([made], 7, 4), countOf), 4);
				expect(blocks).toEqual([made]);
			}
		}
	}
});

test('finds strips around a window, and panels that follow each other, on one device', () => {
	const window = around(
		{ device: A, first: 3 },
		{ counts: { top: 6, right: 4, bottom: 6, left: 4 }, corner: 'bottom-left', clockwise: true }
	);
	const framed = fit(layout(window));
	expect(framed).toMatchObject({ across: 8, down: 6 });
	const found = fromSegments(toSegments(framed, countOf), framed.down);
	expect(found.blocks).toEqual(window);

	const wiring = { ...SIMPLEST, zigzag: true };
	const pair = [
		block({ across: 4, down: 4, wiring }),
		block({ x: 4, across: 4, down: 4, first: 16, wiring })
	];
	const side = layout(pair, 8, 4);
	expect(fromSegments(toSegments(side, countOf), 4).blocks).toEqual(pair);
});

test('what no wiring explains stays as it is', () => {
	const drawn = [0, 9, 4, 2, 7, undefined, 3, 30];
	const odd: Segment[] = drawn.map((led) => ({
		device_id: led === undefined ? GAP : A,
		start: led ?? 0,
		end: led ?? 0,
		invert: false
	}));
	const read = fromSegments(odd, 2);
	expect(ledsOf(read.blocks[0]!).leds).toEqual(drawn);
	expect(pictureOf(read, countOf).places.map((place) => place?.led)).toEqual(drawn);
});

test('whatever LedFx has stored stays the same when nobody changes it', () => {
	// Always the same numbers, so that a failure comes back.
	let seed = 7;
	const random = (below: number) => (seed = (seed * 48271) % 2147483647) % below;
	for (let i = 0; i < 300; i++) {
		const rows = 1 + random(6);
		const segments = Array.from({ length: 1 + random(8) }, (): Segment => {
			const start = random(40);
			const device_id = [GAP, A, B][random(3)] as Segment['device_id'];
			return { device_id, start, end: start + random(20), invert: random(2) === 1 };
		});
		const read = fromSegments(segments, rows);
		const leds = segments.flatMap(({ device_id, start, end, invert }) =>
			Array.from({ length: end - start + 1 }, (_, at) =>
				device_id === GAP ? '' : `${device_id} ${invert ? end - at : start + at}`
			)
		);
		const shown = pictureOf(read, () => Infinity).places.map((place) =>
			place ? `${read.blocks[place.block]!.device} ${place.led}` : ''
		);
		expect(shown).toEqual(leds.slice(0, read.across * read.down));
	}
});

test('tells which blocks are in the same place, or use the same LEDs', () => {
	const blocks = [block({ across: 2 }), block({ x: 1, across: 2, first: 3 })];
	expect(pictureOf(layout(blocks), countOf).collisions).toEqual([[0, 1]]);
	expect(sharedLeds(blocks, countOf)).toEqual([[0, 1]]);
	const apart = [block({ across: 2 }), block({ x: 2, across: 2, first: 4 })];
	expect(pictureOf(layout(apart), countOf).collisions).toEqual([]);
	expect(sharedLeds(apart, countOf)).toEqual([]);
});

test('four quarter turns bring a block back, and each shows the same LEDs turned', () => {
	const made = block({
		wiring: { corner: 'bottom-left', along: 'columns', zigzag: true },
		marks: { 2: 'dark' }
	});
	const once = turn(made);
	const { leds } = ledsOf(made);
	// What was the left column, from the bottom up, is the top row.
	expect(ledsOf(once).leds.slice(0, 2)).toEqual([leds[4], leds[0]]);
	expect(turn(turn(turn(once)))).toEqual({ ...made, drawn: undefined });
});

test('a strip that gets another width keeps all its LEDs', () => {
	const strip = block({ across: 256, down: 1 });
	expect(resize(strip, { across: 16 }, 256)).toMatchObject({ across: 16, down: 16 });
	expect(resize(strip, { down: 10 }, 256)).toMatchObject({ across: 26, down: 10 });
	// It had only some of them.
	expect(resize(block(), { across: 5 }, 256)).toMatchObject({ across: 5, down: 2 });
});

test('starts with panels side by side, and strips below each other', () => {
	expect(
		arrange([
			{ id: A, pixels: 256 },
			{ id: B, pixels: 128, rows: 16 }
		])
	).toMatchObject({ across: 24, down: 16, blocks: [{ x: 0 }, { x: 16, across: 8 }] });
	expect(
		arrange([
			{ id: A, pixels: 60 },
			{ id: B, pixels: 48 }
		])
	).toMatchObject({ across: 60, down: 2, blocks: [{ y: 0 }, { y: 1 }] });
});

test('takes the grid that a device reports, and leaves what comes after it', () => {
	// 8 by 16, with a strip of 40 after it.
	const device = { id: A, pixels: 168, rows: 8, columns: 16 };
	expect(guess(device)).toMatchObject({ down: 8, across: 16, first: 0 });
	// What is left over is no grid of its own.
	expect(guess({ ...device, pixels: 192 }, 128)).toMatchObject({ first: 128, down: 8, across: 8 });
});

test('goes round either way from any corner', () => {
	const counts = { top: 3, right: 2, bottom: 3, left: 0 };
	const route = (corner: Block['wiring']['corner'], clockwise: boolean) =>
		around({ device: A, first: 0 }, { counts, corner, clockwise }).map(
			({ x, y, first, wiring }) => `${x},${y} ${first} ${wiring.corner}`
		);
	expect(route('top-left', true)).toEqual(['0,0 0 top-left', '3,1 3 top-left', '0,3 5 top-right']);
	expect(route('bottom-left', false)).toEqual([
		'0,3 0 top-left',
		'3,1 3 bottom-left',
		'0,0 5 top-right'
	]);
});

test('a block that grows moves what is below and beside it', () => {
	const strip = block({ across: 48, down: 1 });
	const blocks = [strip, block({ y: 1 }), block({ x: 48, across: 2, down: 1 })];
	const after = swap(blocks, 0, resize(strip, { across: 16 }, 48));
	expect(after).toMatchObject([{ across: 16, down: 3 }, { y: 3 }, { x: 48, y: 0 }]);
	expect(sized(layout(blocks, 50, 3), after)).toMatchObject({ across: 50, down: 5 });
});

test('the picture shrinks with its blocks, unless it had an empty edge', () => {
	const small = [block({ across: 2 })];
	expect(sized(layout([block()], 4, 2), small)).toMatchObject({ across: 2, down: 2 });
	expect(sized(layout([block()], 9, 2), small)).toMatchObject({ across: 9, down: 2 });
});

test('says which LEDs are left', () => {
	const device = { id: A, pixels: 256 };
	expect(firstFree([], device)).toBe(0);
	expect(firstFree([block(), block({ first: 8 }), block({ device: B })], device)).toBe(16);
});

test('a picture of 65,536 LEDs is quick to read and to write', () => {
	const large = block({ across: 256, down: 256, wiring: { ...SIMPLEST, zigzag: true } });
	const start = performance.now();
	const segments = toSegments(layout([large], 256, 256), () => 65536);
	const { blocks } = fromSegments(segments, 256);
	expect(performance.now() - start).toBeLessThan(1000);
	expect(segments).toHaveLength(256);
	expect(blocks).toEqual([large]);
});
