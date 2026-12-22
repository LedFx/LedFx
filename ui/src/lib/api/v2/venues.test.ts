import { beforeEach, expect, test, vi } from 'vitest';
import { v2 } from '../http';
import type { VenueId, VirtualId } from '../types';
import { addVenue, setVenueLights } from './venues';

vi.mock('../http');

beforeEach(() => {
	vi.mocked(v2.PATCH)
		.mockReset()
		.mockResolvedValue({} as never);
	vi.mocked(v2.POST)
		.mockReset()
		.mockResolvedValue({ id: 'hall' } as never);
});

test('lights leave the venue they are in for the new one, in one request', async () => {
	await setVenueLights('hall' as VenueId, ['a', 'd'] as VirtualId[]);
	expect(vi.mocked(v2.PATCH).mock.calls.map((call) => call[1])).toEqual([
		{ params: { path: { venue_id: 'hall' } }, body: { virtual_ids: ['a', 'd'], move: true } }
	]);
	expect(v2.GET).not.toHaveBeenCalled();
});

test('a venue is made with its lights, in one request', async () => {
	await expect(addVenue('Hall', ['a'] as VirtualId[])).resolves.toBe('hall');
	expect(vi.mocked(v2.POST).mock.calls.map((call) => call[1])).toEqual([
		{ body: { name: 'Hall', virtual_ids: ['a'], move: true } }
	]);
	expect(v2.PATCH).not.toHaveBeenCalled();
});
