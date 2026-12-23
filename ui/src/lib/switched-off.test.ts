import { expect, test } from 'vitest';
import type { Virtual } from './api/types';
import { tookOver } from './switched-off';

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
