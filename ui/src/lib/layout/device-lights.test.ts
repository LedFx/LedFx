import { describe, expect, test } from 'vitest';
import { GAP, type Device, type Segment, type Virtual } from '$lib/api/types';
import {
	gridOf,
	isShared,
	lanesOf,
	pairsOf,
	partOf,
	rowsForEveryLed,
	stretchesIn,
	unusedOf,
	usesOf,
	whereOf,
	wireOf,
	type Where
} from './device-lights';

const DEVICE = 'dev_a' as Device['id'];
const strip = (pixels: number, config = {}) => ({ id: DEVICE, pixels, config });
const part = (start: number, end: number, invert = false, device: string = DEVICE): Segment => ({
	device_id: device as Segment['device_id'],
	start,
	end,
	invert
});
const light = (name: string, segments: Segment[], extra: object = {}) =>
	({ id: name, name, segments, config: {}, device_id: null, active: true, ...extra }) as Virtual;
const own = (segments: Segment[], config: object = {}, active = false) =>
	light('own', segments, { device_id: DEVICE, config, active });

/** Four rows of four, wired to and fro. */
const ZIGZAG = [part(0, 3), part(4, 7, true), part(8, 11), part(12, 15, true)];
const zigzag = own(ZIGZAG, { rows: 4 });
const straight = own([part(0, 15)], { rows: 4 });
const places = (...found: number[]) => new Set(found);

describe('a device is shared', () => {
	const whole = own([part(0, 9)]);
	const room = light('room', [part(0, 19, false, 'dev_b'), part(0, 9, true)]);

	test('once a light has only a part of it', () => {
		expect(isShared(strip(10), [whole, light('left', [part(0, 4)])])).toBe(true);
		expect(isShared(strip(10), [own([part(0, 8)])])).toBe(true);
	});

	test('and once several lights have all of it', () => {
		expect(isShared(strip(10), [whole, room])).toBe(true);
	});

	test('but not by one light that has all of it, wherever else that is', () => {
		expect(isShared(strip(10), [whole])).toBe(false);
		expect(isShared(strip(10), [room])).toBe(false);
	});

	test('nor without lights, and not while nobody knows how long it is', () => {
		expect(isShared(strip(10), [])).toBe(false);
		expect(isShared(strip(0), [light('left', [part(0, 4)]), room])).toBe(false);
	});

	test('and not by a light that only has LEDs which are gone', () => {
		const old = light('old', [part(10, 19)]);
		expect(isShared(strip(10), [whole, old])).toBe(false);
	});

	test('LEDs that a light has twice count once', () => {
		expect(isShared(strip(10), [light('left', [part(0, 4), part(0, 4)])])).toBe(true);
	});
});

describe('where the LEDs are', () => {
	test('a strip goes from its first LED to its last, also if its own light runs backwards', () => {
		expect(gridOf(strip(3), [own([part(0, 2, true)])])).toEqual({
			across: 3,
			down: 1,
			leds: [0, 1, 2]
		});
	});

	test('a matrix is as its own light has it', () => {
		const grid = gridOf(strip(16), [zigzag]);
		expect(grid).toMatchObject({ across: 4, down: 4 });
		expect(grid.leds.slice(0, 8)).toEqual([0, 1, 2, 3, 7, 6, 5, 4]);
	});

	test('a place without an LED stays empty', () => {
		const cut = own([part(0, 0, false, GAP), part(0, 6)], { rows: 2 });
		expect(gridOf(strip(7), [cut]).leds).toEqual([undefined, 0, 1, 2, 3, 4, 5, 6]);
	});

	test.each([
		['its rows aren’t whole', own([part(0, 14)], { rows: 4 }), 15],
		['it has an LED twice', own([part(0, 7), part(0, 7)], { rows: 4 }), 8],
		['each part of it shows the same', own(ZIGZAG, { rows: 4, mapping: 'copy' }), 16],
		['it lacks LEDs that another light has', own([part(0, 7)], { rows: 2 }), 16]
	])('a matrix is shown as a strip when %s', (_, matrix, pixels) => {
		const other = light('other', [part(0, pixels - 1)]);
		expect(gridOf(strip(pixels), [matrix, other])).toMatchObject({ across: pixels, down: 1 });
	});

	test('LEDs that no light has are not forgotten either', () => {
		const lights = [own([part(0, 7)], { rows: 2 }), light('left', [part(0, 3)])];
		const grid = gridOf(strip(16), lights);
		expect(grid).toMatchObject({ across: 16, down: 1 });
		expect(unusedOf(grid, usesOf(strip(16), grid, lights, false)).size).toBe(8);
	});
});

describe('a preview comes in the order of the wire', () => {
	const wire = (device: ReturnType<typeof strip>, ...lights: Virtual[]) =>
		wireOf(gridOf(device, lights), device);

	test('which is right as it is for most', () => {
		expect(wire(strip(4), own([part(0, 3)]))).toBeUndefined();
		expect(wire(strip(4))).toBeUndefined();
		expect(wire(strip(16), straight)).toBeUndefined();
	});

	test('and is put right for a zigzag', () => {
		expect(wire(strip(16), zigzag)?.slice(4, 8)).toEqual([7, 6, 5, 4]);
	});

	test.each([
		[7, 1],
		[65_535, 1],
		[65_536, 2], // 256 × 256
		[512 * 512, 8], // 4 rows would have 65,536 each
		[196_605, 3]
	])('every one of %i LEDs comes in %i rows', (pixels, rows) => {
		expect(rowsForEveryLed(pixels)).toBe(rows);
	});

	test('and for a device that begins at another LED', () => {
		expect(wire(strip(4, { center_offset: 1 }))).toEqual([1, 2, 3, 0]);
		expect(wire(strip(4, { center_offset: -5 }))).toEqual([3, 0, 1, 2]);
	});
});

describe('says where', () => {
	const row = gridOf(strip(12), []);
	const matrix = gridOf(strip(16), [straight]);
	test.each<[string, typeof row, Set<number>, Where]>([
		['LEDs', row, places(0, 1, 5), { kind: 'leds', stretches: [from(0, 1), from(5, 5)] }],
		['too many ranges of LEDs', row, places(0, 2, 4, 6), { kind: 'many', count: 4 }],
		['rows', matrix, places(4, 5, 6, 7), { kind: 'rows', stretches: [from(1, 1)] }],
		['columns', matrix, places(0, 4, 8, 12), { kind: 'columns', stretches: [from(0, 0)] }],
		[
			'a corner',
			matrix,
			places(2, 3, 6, 7),
			{ kind: 'block', rows: from(0, 1), columns: from(2, 3) }
		],
		['a shape', matrix, places(0, 5, 10), { kind: 'many', count: 3 }]
	])('%s', (_, grid, of, where) => {
		expect(whereOf(grid, of)).toEqual(where);
	});

	test('a row that begins without an LED is still one', () => {
		const cut = own([part(0, 0, false, GAP), part(0, 6)], { rows: 2 });
		expect(stretchesIn(gridOf(strip(7), [cut]), places(1, 2, 3))).toEqual([from(0, 0)]);
	});

	test('rows with a cut corner are whole rows', () => {
		const cut = own([part(0, 0, false, GAP), part(0, 6)], { rows: 2 });
		const grid = gridOf(strip(7), [cut]);
		expect(whereOf(grid, places(1, 2, 3))).toEqual({ kind: 'rows', stretches: [from(0, 0)] });
		expect(whereOf(grid, places(4, 5, 6, 7))).toEqual({ kind: 'rows', stretches: [from(1, 1)] });
	});
});

function from(start: number, end: number) {
	return { start, end };
}

describe('which part of a light over several devices a device is', () => {
	const other = (start: number, end: number) => part(start, end, false, 'dev_b');
	const gap = (count: number) => part(0, count - 1, false, GAP);
	/** Two strips of 5 in each of two rows. This device is the second one. */
	const PICTURE = [other(0, 4), part(0, 4), other(5, 9), other(10, 14)];

	test.each<[string, Segment[], object, Where]>([
		['LEDs', [other(0, 9), part(0, 4)], {}, { kind: 'leds', stretches: [from(10, 14)] }],
		[
			'turned round',
			[other(0, 9), part(0, 4, true)],
			{},
			{ kind: 'leds', stretches: [from(10, 14)] }
		],
		[
			'in two pieces',
			[part(0, 2), other(0, 9), part(3, 4)],
			{},
			{ kind: 'leds', stretches: [from(0, 2), from(13, 14)] }
		],
		[
			'after a gap, which counts as in the light’s settings',
			[other(0, 9), gap(5), part(0, 4)],
			{},
			{ kind: 'leds', stretches: [from(15, 19)] }
		],
		[
			'a part of a row',
			PICTURE,
			{ rows: 2 },
			{ kind: 'block', rows: from(0, 0), columns: from(5, 9) }
		],
		['a row', [other(0, 4), part(0, 4)], { rows: 2 }, { kind: 'rows', stretches: [from(1, 1)] }],
		[
			'columns',
			[part(0, 1), other(0, 2), part(2, 3, true), other(3, 5)],
			{ rows: 2 },
			{ kind: 'columns', stretches: [from(0, 1)] }
		],
		[
			'without LEDs that are gone',
			[other(0, 9), part(0, 9)],
			{},
			{ kind: 'leds', stretches: [from(10, 14)] }
		]
	])('%s', (_, segments, config, where) => {
		expect(partOf(strip(5), light('room', segments, { config }))).toEqual(where);
	});

	test('nothing for a light that is on this device only', () => {
		expect(partOf(strip(5), light('left', [part(0, 2), gap(2), part(3, 4)]))).toBeUndefined();
	});

	test('nothing when each device shows the whole light', () => {
		const copy = light('room', [other(0, 9), part(0, 4)], { config: { mapping: 'copy' } });
		expect(partOf(strip(5), copy)).toBeUndefined();
	});

	test('nothing when LedFx leaves its LEDs out, as they fill no row', () => {
		const uneven = light('room', [other(0, 9), part(0, 0)], { config: { rows: 2 } });
		expect(partOf(strip(5), uneven)).toBeUndefined();
	});
});

describe('which light uses what', () => {
	const usesWith = (hasOwn: boolean, pixels: number, ...lights: Virtual[]) =>
		usesOf(strip(pixels), gridOf(strip(pixels), lights), lights, hasOwn);
	const uses = (pixels: number, ...lights: Virtual[]) => usesWith(false, pixels, ...lights);
	const names = (all: { light: Virtual }[]) => all.map(({ light }) => light.name);
	const whole = own([part(0, 9)]);
	const [left, right] = [light('left', [part(0, 4)]), light('right', [part(5, 7)])];

	test('in the order of the device, whatever the lights are called', () => {
		expect(names(uses(10, right, left))).toEqual(['left', 'right']);
	});

	test('the device’s own light comes first, and only if asked for', () => {
		expect(names(uses(10, whole, left))).toEqual(['left']);
		expect(names(usesWith(true, 10, left, whole))).toEqual(['own', 'left']);
		expect(names(uses(10, own([part(0, 8)]), left))).toEqual(['own', 'left']); // not all of it
	});

	test('of a zigzag, the rows', () => {
		const lower = light('lower', ZIGZAG.slice(2), { config: { rows: 2 } });
		expect(uses(16, zigzag, lower)[0]!.where).toEqual({ kind: 'rows', stretches: [from(2, 3)] });
	});

	test('what is left over, but not where there is no LED', () => {
		expect([...unusedOf(gridOf(strip(10), []), uses(10, left, right))]).toEqual([8, 9]);
		const cut = own([part(0, 0, false, GAP), part(0, 6)], { rows: 2 });
		const grid = gridOf(strip(7), [cut]);
		expect([...unusedOf(grid, uses(7, cut, light('upper', [part(0, 2)])))]).toEqual([4, 5, 6, 7]);
	});

	test('lights on the same LEDs are pairs, and lie in lanes of their own', () => {
		const middle = light('middle', [part(3, 6)]);
		const all = uses(10, left, middle, right);
		expect(pairsOf(all).map(({ a, b, places }) => [a.light.name, b.light.name, ...places])).toEqual(
			[
				['left', 'middle', 3, 4],
				['middle', 'right', 5, 6]
			]
		);
		expect(lanesOf(all).map(names)).toEqual([['left', 'right'], ['middle']]);
	});
});
