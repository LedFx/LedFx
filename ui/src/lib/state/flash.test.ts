import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '$lib/api/errors';
import { flashUntil } from './flash';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

function press() {
	const api = {
		startFlash: vi.fn(async () => `fls_${api.startFlash.mock.calls.length}`),
		holdFlash: vi.fn(async (id: string, ms: number): Promise<void> => void [id, ms])
	};
	const finger = new AbortController();
	return { api, finger, flash: flashUntil(finger.signal, api) };
}

test('it is held for as long as the finger is down, and then fades', async () => {
	const { api, finger, flash } = press();
	await vi.advanceTimersByTimeAsync(2500);
	expect(api.holdFlash.mock.calls).toEqual([
		['fls_1', 2000],
		['fls_1', 2000]
	]);
	finger.abort();
	await flash;
	expect(api.holdFlash).toHaveBeenLastCalledWith('fls_1', 0);
	await vi.advanceTimersByTimeAsync(5000);
	expect(api.holdFlash).toHaveBeenCalledTimes(3);
});

test('a tap that is over before LedFx answers fades too', async () => {
	const { api, finger, flash } = press();
	finger.abort();
	await flash;
	expect(api.holdFlash.mock.calls).toEqual([['fls_1', 0]]);
});

test('one that ended for want of word starts again while the finger is down', async () => {
	const { api, finger, flash } = press();
	api.holdFlash.mockRejectedValueOnce(new ApiError(404, 'It has ended.'));
	await vi.advanceTimersByTimeAsync(1500);
	expect(api.startFlash).toHaveBeenCalledTimes(2);
	api.holdFlash.mockRejectedValueOnce(new ApiError(404, 'It has ended.'));
	finger.abort();
	await flash;
	expect(api.holdFlash).toHaveBeenLastCalledWith('fls_2', 0);
	expect(api.startFlash).toHaveBeenCalledTimes(2);
});

test('a connection that breaks is told', async () => {
	const { api, flash } = press();
	const told = expect(flash).rejects.toThrow('No answer');
	api.holdFlash.mockRejectedValueOnce(new ApiError(0, 'No answer'));
	await vi.advanceTimersByTimeAsync(1500);
	await told;
});

test('a finger that lifts while LedFx is asked to go on ends it too', async () => {
	const { api, finger, flash } = press();
	api.holdFlash.mockImplementationOnce(async () => finger.abort());
	await vi.advanceTimersByTimeAsync(1500);
	await flash;
	expect(api.holdFlash.mock.calls).toEqual([
		['fls_1', 2000],
		['fls_1', 0]
	]);
});
