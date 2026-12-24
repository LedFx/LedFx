import type { Venue } from '$lib/api/types';
import { m } from '$lib/paraglide/messages.js';
import { attempt } from './attempt';
import type { LedFx } from './ledfx.svelte';

/** Colours the lights of a set of pads. The pad that is on gives them their own colours back. */
export const togglePad = ({ api }: Pick<LedFx, 'api'>, { id, pressed }: Venue, pad: number) =>
	pad === pressed
		? attempt(m.venue_pads_release_failed(), () => api.releasePads(id))
		: attempt(m.venue_pads_colour_failed(), () => api.pressPad(id, pad));
