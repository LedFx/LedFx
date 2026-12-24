import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { Starting } from './starting.svelte';

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

test('a double click counts once, and a later press again', async () => {
	const start = vi.fn(async () => {});
	const starting = new Starting();
	await starting.run('No', start);
	await starting.run('No', start);
	expect(start).toHaveBeenCalledTimes(1);
	vi.advanceTimersByTime(600);
	await starting.run('No', start);
	expect(start).toHaveBeenCalledTimes(2);
});

test('another one between two presses makes them no double click', async () => {
	const start = vi.fn(async () => {});
	const [one, other] = [new Starting(), new Starting()];
	for (const each of [one, other, one]) await each.run('No', start);
	expect(start).toHaveBeenCalledTimes(3);
});

test('what failed can be tried again at once', async () => {
	const start = vi.fn(async () => {});
	start.mockRejectedValueOnce(new Error('Not now'));
	const starting = new Starting();
	await starting.run('No', start);
	await starting.run('No', start);
	expect(start).toHaveBeenCalledTimes(2);
});

test('nothing is started twice while LedFx is at it', async () => {
	let done = () => {};
	const start = vi.fn(() => new Promise<void>((resolve) => (done = resolve)));
	const starting = new Starting();
	const first = starting.run('No', start);
	vi.advanceTimersByTime(5000);
	await starting.run('No', start);
	expect(start).toHaveBeenCalledTimes(1);
	expect(starting.busy).toBe(true);
	done();
	await first;
	expect(starting.busy).toBe(false);
});

test('two that fail at once can both be tried again', async () => {
	const start = vi.fn(() => Promise.reject(new Error('Not now')));
	const [one, other] = [new Starting(), new Starting()];
	await Promise.all([one.run('No', start), other.run('No', start)]);
	expect([one.busy, other.busy]).toEqual([false, false]);
});
