import { describe, expect, test } from 'vitest';
import { GAP, type Segment, type Virtual } from '$lib/api/types';
import { cut, evenBorders, moveBorder, partsOf, planOf, setLength } from './split';
import { m } from '$lib/paraglide/messages.js';

const part = (device: string, start: number, end: number, invert = false): Segment => ({
	device_id: device as Segment['device_id'],
	start,
	end,
	invert
});

/** The LED that each place of a light shows, in the light's own order, as LedFx goes through it. */
const order = (segments: Segment[]) =>
	segments.flatMap(({ device_id, start, end, invert }) =>
		Array.from({ length: end - start + 1 }, (_, i) =>
			device_id === GAP ? GAP : `${device_id}:${invert ? end - i : start + i}`
		)
	);

const present = () => false;
const config = { name: 'Shelf', rows: 1, rotate: 0, mapping: 'span', blur: 2 };
const light = (segments: Segment[], extra: object = {}) =>
	({ segments, config: { ...config, ...extra } }) as unknown as Virtual;
const planned = (segments: Segment[], extra: object = {}) => {
	const plan = planOf(light(segments, extra), present);
	if (!plan || 'reason' in plan) throw new Error(plan?.reason ?? 'nothing to split');
	return plan;
};

describe('cut', () => {
	test('a run of one device', () => {
		expect(cut([part('a', 10, 19)], 0, 4)).toEqual([part('a', 10, 13)]);
		expect(cut([part('a', 10, 19)], 4, 10)).toEqual([part('a', 14, 19)]);
	});

	test('of a reversed run, the first places are its last LEDs', () => {
		expect(cut([part('a', 10, 19, true)], 0, 4)).toEqual([part('a', 16, 19, true)]);
		expect(cut([part('a', 10, 19, true)], 4, 10)).toEqual([part('a', 10, 15, true)]);
	});

	const room = [part('a', 0, 3), part(GAP, 0, 1), part('b', 5, 9, true), part('a', 8, 9)];

	test('over devices, gaps and reversed runs, the pieces in order are the light again', () => {
		const length = order(room).length;
		for (let a = 1; a < length; a++) {
			for (let b = a + 1; b < length; b++) {
				const pieces = [cut(room, 0, a), cut(room, a, b), cut(room, b, length)];
				expect(pieces.map((piece) => order(piece).length)).toEqual([a, b - a, length - b]);
				expect(pieces.flatMap(order)).toEqual(order(room));
			}
		}
	});

	test('a segment that it takes all of stays as it was', () => {
		expect(cut(room, 4, 11)).toEqual([room[1], room[2]]);
	});
});

describe('planOf', () => {
	test('a strip is cut between its LEDs', () => {
		expect(planned([part('a', 0, 9)])).toEqual({ unit: 'LED', units: 10, width: 1 });
	});

	test('a matrix is cut between its rows', () => {
		expect(planned([part('a', 0, 63)], { rows: 8 })).toEqual({ unit: 'row', units: 8, width: 8 });
	});

	test('a light with one LED has nothing to split', () => {
		expect(planOf(light([part('a', 0, 0)]), present)).toBeUndefined();
		expect(planOf(light([part('a', 0, 0), part(GAP, 0, 4)]), present)).toBeUndefined();
		expect(planOf(light([]), present)).toBeUndefined();
	});

	test.each([
		['a device that is gone', [part('gone', 0, 9)], {}, m.split_missing_device()],
		['rows that are not full', [part('a', 0, 9)], { rows: 3 }, m.split_uneven_rows()],
		['LEDs used twice', [part('a', 0, 9), part('a', 5, 14)], {}, m.split_uses_twice()],
		[
			'a matrix on each piece',
			[part('a', 0, 63), part('b', 0, 63)],
			{ rows: 8, mapping: 'copy' },
			m.split_repeats_matrix()
		]
	])('says why not for %s', (_, segments, extra, reason) => {
		const plan = planOf(light(segments, extra), ({ device_id }) => String(device_id) === 'gone');
		expect(plan && 'reason' in plan && plan.reason).toBe(reason);
	});
});

describe('borders', () => {
	test('even to begin with', () => {
		expect(evenBorders(10, 2)).toEqual([5]);
		expect(evenBorders(10, 3)).toEqual([3, 7]);
		expect(evenBorders(3, 3)).toEqual([1, 2]);
	});

	test('one stops short of its neighbours, so that every part keeps something', () => {
		expect(moveBorder([3, 6], 0, 9, 10)).toEqual([5, 6]);
		expect(moveBorder([3, 6], 1, 0, 10)).toEqual([3, 4]);
		expect(moveBorder([3, 6], 1, 12, 10)).toEqual([3, 9]);
		expect(moveBorder([3, 6], 0, -2, 10)).toEqual([1, 6]);
	});

	test('a typed length moves the border after the part, and of the last one the border before', () => {
		expect(setLength([3, 6], 0, 4, 10)).toEqual([4, 6]);
		expect(setLength([3, 6], 1, 5, 10)).toEqual([3, 8]);
		expect(setLength([3, 6], 2, 2, 10)).toEqual([3, 8]);
		expect(setLength([3, 6], 0, 99, 10)).toEqual([5, 6]);
	});
});

describe('partsOf', () => {
	test('each has the settings of the light and its slice of the segments', () => {
		const segments = [part('a', 0, 9)];
		expect(partsOf(light(segments), planned(segments), [4])).toEqual([
			{ config, segments: [part('a', 0, 3)] },
			{ config, segments: [part('a', 4, 9)] }
		]);
	});

	test('of a matrix, each keeps its width, and one row is a strip that can’t turn', () => {
		const segments = [part('a', 0, 31)];
		const extra = { rows: 4, rotate: 1 };
		const parts = partsOf(light(segments, extra), planned(segments, extra), [3]);
		expect(parts.map((each) => each.segments)).toEqual([[part('a', 0, 23)], [part('a', 24, 31)]]);
		expect(parts.map((each) => [each.config.rows, each.config.rotate])).toEqual([
			[3, 1],
			[1, 0]
		]);
	});

	test('a light that repeats on its pieces keeps doing so', () => {
		const segments = [part('a', 0, 9), part('b', 0, 9)];
		const extra = { mapping: 'copy' };
		const parts = partsOf(light(segments, extra), planned(segments, extra), [15]);
		expect(parts.map((each) => each.config.mapping)).toEqual(['copy', 'copy']);
		expect(parts[0]!.segments).toEqual([part('a', 0, 9), part('b', 0, 4)]);
	});

	test('a part on a device that is gone stays as it is', () => {
		const segments = [part('a', 0, 4), part('gone', 0, 9, true)];
		const parts = partsOf(light(segments), { unit: 'LED', units: 15, width: 1 }, [5]);
		expect(parts[1]!.segments).toEqual([part('gone', 0, 9, true)]);
	});
});
