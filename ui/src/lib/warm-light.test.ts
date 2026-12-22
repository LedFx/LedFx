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
