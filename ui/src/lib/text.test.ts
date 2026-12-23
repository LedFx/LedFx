import { expect, test } from 'vitest';
import type { VirtualId } from './api/types';
import { whyNot, freeName } from './text';

test('says which light and why', () => {
	const missed = [
		{ virtual_id: 'vrt_a', reason: 'Cannot activate, no segments' },
		{ virtual_id: 'vrt_b', reason: 'It failed; the log has the details' }
	] as { virtual_id: VirtualId; reason: string }[];
	expect(whyNot(missed, (id) => (id === 'vrt_a' ? 'Shelf' : undefined))).toBe(
		'Shelf: Cannot activate, no segments A removed light: It failed; the log has the details'
	);
});

test('a name that is taken gets the first free number', () => {
	expect(freeName('Bass wave', [])).toBe('Bass wave');
	expect(freeName('Bass wave', ['bass wave ', 'Bass wave 2', 'Rain'])).toBe('Bass wave 3');
});
