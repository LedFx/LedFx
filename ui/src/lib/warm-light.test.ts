import { expect, test } from 'vitest';
import type { Virtual } from './api/types';
import { warmLights } from './warm-light';

const light = (id: string, device: string | null, active: boolean, parts = [device]) =>
	({
		id,
		device_id: device,
		active,
		segments: parts.map((device_id) => ({ device_id }))
	}) as Virtual;

test('the devices that a light uses now get it, each on its own light', () => {
	const shelf = light('shelf', 'one', false);
	const desk = light('desk', 'two', false);
	const bedroom = light('bedroom', 'three', false);
	const room = light('room', null, true, ['one', 'gap', 'two']);
	expect(warmLights([shelf, desk, bedroom, room])).toEqual(['shelf', 'desk']);
	expect(warmLights([shelf, desk, bedroom, { ...room, active: false }])).toEqual([
		'shelf',
		'desk',
		'bedroom'
	]);
	expect(warmLights([])).toEqual([]);
});

test('a light laid over other devices too is left out, one with gaps is not', () => {
	const wide = light('wide', 'one', false, ['one', 'two']);
	const matrix = light('matrix', 'two', false, ['two', 'gap', 'two']);
	const other = light('other', 'three', false);
	expect(warmLights([wide, matrix, other])).toEqual(['matrix', 'other']);
	// Nor do lights that are off get it in its place.
	const room = light('room', null, true, ['one']);
	expect(warmLights([wide, matrix, other, room])).toEqual([]);
});
