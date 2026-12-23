<!-- A set of pads to play. Pressing the one that is on gives the lights their own colours back. -->
<script lang="ts">
	import type { Venue } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import PadGrid from './pad-grid.svelte';
	import PadsNotShown from './pads-not-shown.svelte';

	let { venue }: { venue: Venue } = $props();
	const ledfx = useLedFx();
	const press = (pad: number) =>
		pad === venue.pressed
			? attempt(m.venue_pads_release_failed(), () => ledfx.api.releasePads(venue.id))
			: attempt(m.venue_pads_colour_failed(), () => ledfx.api.pressPad(venue.id, pad));
</script>

<section class="mt-6 grid grid-cols-1 gap-3">
	<h2 class="truncate font-medium">{venue.name}</h2>
	<PadGrid grid={venue} label={venue.name} pressed={venue.pressed} onpress={press} />
	<PadsNotShown {venue} />
</section>
