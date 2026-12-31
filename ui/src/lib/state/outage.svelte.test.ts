import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { GAP_MS, LEAVING_MS, Outage } from './outage.svelte';

let outage: Outage;
beforeEach(() => {
	vi.useFakeTimers();
	outage = new Outage();
});
afterEach(() => void vi.useRealTimers());

test('it is felt after a moment, however often LedFx is tried meanwhile', () => {
	outage.begins();
	vi.advanceTimersByTime(GAP_MS - 1);
	outage.begins();
	expect(outage.isFelt).toBe(false);
	vi.advanceTimersByTime(1);
	expect(outage.isFelt).toBe(true);
	outage.ends();
	expect(outage.isFelt).toBe(false);
});

test('a short one is never felt, and doesn’t count for the next', () => {
	outage.begins();
	vi.advanceTimersByTime(GAP_MS - 1);
	outage.ends();
	vi.advanceTimersByTime(GAP_MS);
	expect(outage.isFelt).toBe(false);
	outage.begins();
	vi.advanceTimersByTime(GAP_MS - 1);
	expect(outage.isFelt).toBe(false);
});

test.each([
	['before', () => (outage.leaves(), outage.begins())],
	['after', () => (outage.begins(), outage.leaves())]
])('a page that is left %s it has longer, but not for ever', (_, leave) => {
	leave();
	vi.advanceTimersByTime(LEAVING_MS - 1);
	expect(outage.isFelt).toBe(false);
	vi.advanceTimersByTime(1);
	expect(outage.isFelt).toBe(true);
});

test('what is felt already stays as the page is left', () => {
	outage.begins();
	vi.advanceTimersByTime(GAP_MS);
	outage.leaves();
	expect(outage.isFelt).toBe(true);
});
