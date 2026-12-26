<!-- A set of pads to play. Pressing the one that is on gives the lights their own colors back. -->
<script lang="ts">
	import type { Venue } from '$lib/api/types';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { PadPresses } from '$lib/state/pad-presses';
	import PadGrid from './pad-grid.svelte';
	import PadsNotShown from './pads-not-shown.svelte';

	let { venue }: { venue: Venue } = $props();
	const presses = new PadPresses(useLedFx(), () => venue);
</script>

<section class="mt-6 grid grid-cols-1 gap-3">
	<h2 class="truncate font-medium">{venue.name}</h2>
	<PadGrid
		grid={venue}
		label={venue.name}
		pressed={presses.pressed}
		onpress={(pad) => presses.toggle(pad)}
	/>
	<PadsNotShown {venue} />
</section>
