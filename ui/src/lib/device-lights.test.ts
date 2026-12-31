import { expect, test } from 'vitest';
import type { Device, Virtual } from './api/types';
import { sayClash, sayShare, sayWhere } from './device-lights';
import { gridOf, usesOf } from './layout/device-lights';
import { m } from '$lib/paraglide/messages.js';

const id = 'dev_a' as Device['id'];
const light = (name: string, start: number, end: number, extra: object = {}) =>
	({
		id: name,
		name,
		segments: [{ device_id: id, start, end, invert: false }],
		config: {},
		device_id: null,
		active: true,
		...extra
	}) as unknown as Virtual;

/** What the page says of 30 LEDs. The word joiners that it has in ranges are left out. */
function said(...lights: Virtual[]) {
	const device = { id, pixels: 30 };
	const grid = gridOf(device, lights);
	const uses = usesOf(device, grid, lights);
	const plain = (text?: string) => text?.replaceAll('\u2060', '');
	return {
		share: plain(sayShare(grid, uses, 30)),
		clash: plain(sayClash(grid, uses)),
		where: uses.map(({ where }) => plain(sayWhere(where)))
	};
}

const matrix = light('Panel', 0, 29, { device_id: id, active: false, config: { rows: 5 } });
const sofa = light('Sofa', 0, 9);
const shelf = light('Shelf', 10, 19);

test('says how many lights share the device, and what is left', () => {
	expect(said(sofa)).toEqual({
		share: m.device_lights_one({ name: 'Sofa', used: 10, count: 30 }),
		clash: undefined,
		where: ['LEDs 1–10']
	});
	expect(said(sofa, shelf).share).toBe(
		`${m.device_lights_share({ lights: 2, count: 30 })} ${m.device_lights_unused_leds({ count: 10, ranges: '21–30' })}`
	);
	expect(said(sofa, light('Shelf', 10, 28)).share).toMatch(/ LED 30 is not used\.$/);
	expect(said(sofa, shelf, light('TV', 20, 29)).share).toBe(
		m.device_lights_share({ lights: 3, count: 30 })
	);
});

test('says rows of a matrix, or how many LEDs', () => {
	const upper = light('Upper', 0, 11);
	expect(said(matrix, upper, light('Lower', 12, 23))).toEqual({
		share: `${m.device_lights_share({ lights: 2, count: 30 })} ${m.device_lights_unused_rows({ count: 1, ranges: '5' })}`,
		clash: undefined,
		where: ['Rows 1–2', 'Rows 3–4']
	});
	const bit = said(matrix, upper, light('Bit', 14, 15));
	expect(bit.where[1]).toBe('Row 3, columns 3–4');
	expect(bit.share).toMatch(/ 16 LEDs are not used\.$/);
});

test('says which lights can’t be on together', () => {
	const low = light('Low', 5, 14);
	expect(said(sofa, low).clash).toBe(
		'“Sofa” and “Low” both use LEDs 6–10, so only one of them can be on.'
	);
	expect(said(matrix, sofa, low).clash).toBe(
		'“Sofa” and “Low” share some LEDs, so only one of them can be on.'
	);
	expect(said(sofa, low, shelf).clash).toBe('Two lights on the same LEDs can’t be on at once.');
});

test('one that has all LEDs says why the others are off', () => {
	const own = light('Strip', 0, 29, { device_id: id });
	expect(said(own, { ...sofa, active: false })).toMatchObject({
		share: '“Strip” is on and uses all 30 LEDs, so the others are off.',
		clash: undefined
	});
});
