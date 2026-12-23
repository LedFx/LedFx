import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../errors';
import { v2 } from '../http';
import type { VenueId, VirtualId } from '../types';
import { addVenue, changePads, setVenueLights, updateVenue } from './venues';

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
		{ params: { path: { pad_set_id: 'hall' } }, body: { virtual_ids: ['a', 'd'], move: true } }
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

test('a refused size of the grid is named as the form names it', async () => {
	const errors = [{ loc: ['body', 'grid', 'columns'], msg: 'Too many', type: 'validation' }];
	vi.mocked(v2.PATCH).mockRejectedValueOnce(new ApiError(422, 'Too many', {}, errors));
	await expect(updateVenue('hall' as VenueId, { columns: 99 })).rejects.toMatchObject({
		fields: { columns: 'Too many' }
	});
});

test('only the changed pads are sent, and a refusal is at the pad', async () => {
	const errors = [{ loc: ['body', 'changed_pads', 1, 'gradient'], msg: 'No', type: 'validation' }];
	vi.mocked(v2.PATCH).mockRejectedValueOnce(new ApiError(422, 'No', {}, errors));
	const gradient = 'linear-gradient(90deg, #ff0000 0%, #0000ff 100%)';
	const call = changePads('hall' as VenueId, { 7: gradient, 3: '#ff0000' });
	await expect(call).rejects.toMatchObject({ fields: { 7: 'No' } });
	expect(vi.mocked(v2.PATCH).mock.calls[0]![1]).toEqual({
		params: { path: { pad_set_id: 'hall' } },
		body: {
			changed_pads: [
				{ pad_index: 3, color: '#ff0000' },
				{ pad_index: 7, gradient }
			]
		}
	});
});
