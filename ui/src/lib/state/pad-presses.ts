import { toast } from 'svelte-sonner';
import type { Venue } from '$lib/api/types';
import { m } from '$lib/paraglide/messages.js';
import { Draft } from './draft.svelte';
import type { LedFx } from './ledfx.svelte';

/**
 * Plays a set of pads. A press shows at once. LedFx gets one at a time, and of those that wait only
 * the last: side by side, an earlier one could arrive last over a weak Wi-Fi.
 */
export class PadPresses {
	#venue: () => Venue;
	#draft: Draft;

	constructor({ api }: Pick<LedFx, 'api'>, venue: () => Venue) {
		this.#venue = venue;
		this.#draft = new Draft(
			({ pressed }) =>
				pressed === null
					? api.releasePads(venue().id)
					: api.pressPad(venue().id, pressed as number),
			(_, pressed, reason) =>
				toast.error(
					pressed === null ? m.venue_pads_release_failed() : m.venue_pads_color_failed(),
					{ description: reason }
				)
		);
	}

	/** The pad that is on, counted from 0. */
	get pressed(): number | null {
		const { pressed } = this.#venue();
		return this.#draft.over({ pressed }).pressed as number | null;
	}

	/** Colors the lights. The pad that is on gives them their own colors back. */
	toggle(pad: number): void {
		void this.#draft.set('pressed', pad === this.pressed ? null : pad);
	}
}
