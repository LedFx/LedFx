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

/**
 * What the page says of 30 LEDs. The word joiners that it has in ranges are left out. The device's own
 * light was off when the page opened.
 */
function said(...lights: Virtual[]) {
	const device = { id, pixels: 30 };
	const grid = gridOf(device, lights);
	const uses = usesOf(device, grid, lights, false);
	const plain = (text?: string) => text?.replaceAll('\u2060', '');
	const { now, others } = sayShare(
		grid,
		uses,
		30,
		lights.find(({ device_id }) => device_id === id)
	);
	return {
		share: plain(now),
		others: others.map(plain),
		clash: plain(sayClash(grid, uses)),
		where: uses.map(({ where }) => plain(sayWhere(where)))
	};
}

const matrix = light('Panel', 0, 29, { device_id: id, active: false, config: { rows: 5 } });
const sofa = light('Sofa', 0, 9);
const shelf = light('Shelf', 10, 19);

test('says how many lights share the device, and what is left', () => {
	expect(said(sofa)).toMatchObject({
		share: m.device_lights_one({ name: 'Sofa', used: 10, count: 30 }),
		clash: undefined,
		where: [m.device_lights_leds({ count: 10, ranges: '1–10' })]
	});
	expect(said(sofa, shelf).share).toBe(
		`${m.device_lights_share({ lights: 2, count: 30 })} ${m.device_lights_unused_leds({ count: 10, ranges: '21–30' })}`
	);
	expect(said(sofa, light('Shelf', 10, 28)).share).toContain(
		m.device_lights_unused_leds({ count: 1, ranges: '30' })
	);
	expect(said(sofa, shelf, light('TV', 20, 29)).share).toBe(
		m.device_lights_share({ lights: 3, count: 30 })
	);
});

test('says rows of a matrix, or how many LEDs', () => {
	const upper = light('Upper', 0, 11);
	expect(said(matrix, upper, light('Lower', 12, 23))).toMatchObject({
		share: `${m.device_lights_share({ lights: 2, count: 30 })} ${m.device_lights_unused_rows({ count: 1, ranges: '5' })}`,
		clash: undefined,
		where: ['1–2', '3–4'].map((ranges) => m.device_lights_rows({ count: 2, ranges }))
	});
	const bit = said(matrix, upper, light('Bit', 14, 15));
	expect(bit.where[1]).toBe(
		m.device_lights_block({ rows: '3', rowCount: 1, columns: '3–4', columnCount: 2 })
	);
	expect(bit.share).toContain(m.device_lights_unused_many({ count: 16 }));
});

test('says which lights can’t be on together', () => {
	const low = light('Low', 5, 14);
	const both = { first: 'Sofa', second: 'Low' };
	expect(said(sofa, low).clash).toBe(m.device_lights_clash_leds({ ...both, ranges: '6–10' }));
	expect(said(matrix, sofa, low).clash).toBe(m.device_lights_clash(both));
	expect(said(sofa, low, shelf).clash).toBe(m.device_lights_clashes());
});

test('one that has all LEDs says why the others are off', () => {
	const strip = light('Strip', 0, 29, { device_id: id });
	const off = { active: false };
	const isOn = (name: string, others: number) => m.device_lights_whole({ name, count: 30, others });
	expect(said(strip, { ...sofa, ...off }).share).toBe(isOn('Strip', 1));
	expect(said({ ...strip, ...off }, { ...sofa, ...off }, light('Room', 0, 29)).share).toBe(
		isOn('Room', 2)
	);
});

test('says all that a light which goes on or off can change it to', () => {
	const off = { active: false };
	const strip = light('Strip', 0, 29, { device_id: id, ...off });
	const room = light('Room', 0, 29, off);
	const states = [
		[strip, room],
		[{ ...strip, active: true }, room],
		[strip, { ...room, active: true }]
	].map((lights) => said(...lights));
	const all = states.map(({ share }) => share);
	expect(new Set(all).size).toBe(3);
	for (const { others } of states) expect(new Set(others)).toEqual(new Set(all));
});
