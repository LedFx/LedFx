import { expect, test } from 'vitest';
import type { VirtualId } from './api/types';
import { whyNot } from './text';

test('says which light and why', () => {
	const missed = [
		{ virtual_id: 'vrt_a', reason: 'Cannot activate, no segments' },
		{ virtual_id: 'vrt_b', reason: 'It failed; the log has the details' }
	] as { virtual_id: VirtualId; reason: string }[];
	expect(whyNot(missed, (id) => (id === 'vrt_a' ? 'Shelf' : undefined))).toBe(
		'Shelf: Cannot activate, no segments A removed light: It failed; the log has the details'
	);
});
