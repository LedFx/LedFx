import { toast } from 'svelte-sonner';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { Venue } from '$lib/api/types';
import { PAUSE_MS } from './draft.svelte';
import { PadPresses } from './pad-presses';
import { m } from '$lib/paraglide/messages.js';

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

/** A LedFx that takes a press when told to, as over a slow connection. */
function setUp() {
	const venue = { id: 'ven_1', pressed: null as number | null };
	const waiting: (() => void)[] = [];
	const sent: (number | null)[] = [];
	const send = (pressed: number | null) =>
		new Promise<void>((done) => {
			sent.push(pressed);
			waiting.push(() => {
				venue.pressed = pressed;
				done();
			});
		});
	const api = {
		pressPad: vi.fn((_: string, pad: number) => send(pad)),
		releasePads: vi.fn(() => send(null))
	};
	const pads = new PadPresses({ api } as never, () => venue as Venue);
	const answer = async () => {
		waiting.shift()!();
		await vi.advanceTimersByTimeAsync(PAUSE_MS);
	};
	return { api, pads, sent, answer };
}

test('a press shows at once, and the same pad lets go', async () => {
	const { pads, sent, answer } = setUp();
	pads.toggle(1);
	expect(pads.pressed).toBe(1);
	await answer();
	expect(pads.pressed).toBe(1);
	pads.toggle(1);
	expect(pads.pressed).toBe(null);
	await answer();
	expect(sent).toEqual([1, null]);
	expect(pads.pressed).toBe(null);
});

test('of quick presses the last one counts, and none can overtake it', async () => {
	const { pads, sent, answer } = setUp();
	for (const pad of [0, 1, 2]) pads.toggle(pad);
	expect(sent).toEqual([0]);
	await answer();
	expect(pads.pressed).toBe(2);
	await answer();
	expect(sent).toEqual([0, 2]);
	expect(pads.pressed).toBe(2);
});

test('a press that fails goes back, and says so', async () => {
	const { api, pads } = setUp();
	const error = vi.spyOn(toast, 'error');
	api.pressPad.mockRejectedValue(new Error('No light is there.'));
	pads.toggle(0);
	await vi.advanceTimersByTimeAsync(PAUSE_MS);
	expect(pads.pressed).toBe(null);
	expect(error).toHaveBeenCalledWith(m.venue_pads_color_failed(), {
		description: 'No light is there.'
	});
});
