import { expect, test } from 'vitest';
import type { Virtual } from './api/types';
import { comesOn, tookOver } from './switched-off';

const light = (id: string, active: boolean, by?: string) =>
	({
		id,
		active,
		off_because: by ? { virtual_id: id, by_virtual_id: by, reason: 'same_leds' } : null
	}) as Virtual;

test('a light says what took its place only while that still has it', () => {
	const shelf = light('shelf', false, 'room');
	const room = light('room', true);
	expect(tookOver(shelf, [shelf, room])).toBe(room);
	expect(tookOver(shelf, [shelf, light('room', false)])).toBeUndefined();
	expect(tookOver(shelf, [shelf])).toBeUndefined();
	expect(tookOver(light('shelf', true), [room])).toBeUndefined();
	expect(tookOver(light('shelf', false), [room])).toBeUndefined();
});

test('a light that is off comes on in a scene if it is in it, has an effect, and keeps its LEDs', () => {
	const on = (device_id: string, start: number, end: number) => ({ device_id, start, end });
	const of = (id: string, segments: object[], more: object = {}) =>
		({
			id,
			active: false,
			effect: { type: 'rainbow' },
			device_id: null,
			segments,
			...more
		}) as Virtual;
	const left = of('left', [on('strip', 0, 9), on('gap', 0, 5)]);
	const right = of('right', [on('strip', 10, 19), on('gap', 0, 5)]);
	const strip = of('strip', [on('strip', 0, 4)], { device_id: 'strip' });

	expect(comesOn(left, [left, right])).toBe(true);
	expect(comesOn(left, [right])).toBe(false);
	expect(comesOn({ ...left, active: true }, [left])).toBe(false);
	const without = { ...left, effect: null };
	expect(comesOn(without, [without])).toBe(false);

	// The scene starts them in this order, and each switches off those in its way.
	const both = of('both', [on('strip', 5, 14)]);
	expect(comesOn(left, [left, both])).toBe(false);
	expect(comesOn(both, [left, both])).toBe(true);
	expect(comesOn(left, [left, { ...both, effect: null }])).toBe(true);
	// A device shows its own light or the others on it, whichever LEDs they have.
	expect(comesOn(right, [right, strip])).toBe(false);
});
