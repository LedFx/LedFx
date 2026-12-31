import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../errors';
import { v2 } from '../http';
import { addVirtuals } from './virtuals';
import { m } from '$lib/paraglide/messages.js';

vi.mock('../http');

const lights = [1, 2, 3].map((n) => ({ config: { name: `Shelf ${n}` }, segments: [] }));

beforeEach(() => {
	vi.mocked(v2.POST).mockReset();
	vi.mocked(v2.DELETE).mockReset();
});

test('makes one after the other, and gives their ids', async () => {
	vi.mocked(v2.POST)
		.mockResolvedValueOnce({ id: 'a' } as never)
		.mockResolvedValueOnce({ id: 'b' } as never)
		.mockResolvedValueOnce({ id: 'c' } as never);
	await expect(addVirtuals(lights)).resolves.toEqual(['a', 'b', 'c']);
	expect(vi.mocked(v2.POST).mock.calls.map((call) => call[1])).toEqual(
		lights.map((body) => ({ body }))
	);
});

test('when one is refused, removes those made and says what LedFx said', async () => {
	const refusal = new ApiError(409, 'A virtual is called “Shelf 3”');
	vi.mocked(v2.POST)
		.mockResolvedValueOnce({ id: 'a' } as never)
		.mockResolvedValueOnce({ id: 'b' } as never)
		.mockRejectedValueOnce(refusal);
	await expect(addVirtuals(lights)).rejects.toBe(refusal);
	expect(vi.mocked(v2.DELETE).mock.calls.map((call) => call[1])).toEqual(
		['a', 'b'].map((virtual_id) => ({ params: { path: { virtual_id } } }))
	);
});

test.each(['No room', 'No room.'])('says so when one can’t be removed again: %s', async (why) => {
	vi.mocked(v2.POST)
		.mockResolvedValueOnce({ id: 'a' } as never)
		.mockRejectedValueOnce(new ApiError(500, why));
	vi.mocked(v2.DELETE).mockRejectedValueOnce(new ApiError(0, 'LedFx didn’t answer'));
	await expect(addVirtuals(lights)).rejects.toThrow(
		m.split_lights_left({ error: 'No room.', names: m.shared_quoted({ name: 'Shelf 1' }) })
	);
});
