<!-- Which lights of a set of pads don't show the pad that is on, and why. -->
<script lang="ts">
	import type { Venue } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { inWords } from '$lib/text';

	let { venue }: { venue: Venue } = $props();
	const ledfx = useLedFx();

	const quoted = (name: string | undefined) =>
		name === undefined ? m.shared_removed_light() : m.shared_quoted({ name });

	type Reason = Venue['notShownOn'][number]['reason'];
	const WHY_NOT = {
		switched_off: m.venue_pads_switched_off,
		pixels_in_use: m.venue_pads_in_use,
		no_pixels: m.venue_pads_no_leds,
		dmx_paused: m.venue_pads_desk_paused,
		silence: m.venue_pads_silence,
		dmx_color: m.venue_pads_desk_color,
		draft: m.venue_pads_draft
	} satisfies Record<Reason, unknown>;
	const missing = $derived(
		(Object.keys(WHY_NOT) as Reason[])
			.map((reason) => ({
				reason,
				lights: venue.notShownOn.filter((each) => each.reason === reason)
			}))
			.filter(({ lights }) => lights.length > 0)
			.map(({ reason, lights }) => ({
				reason,
				count: lights.length,
				names: inWords(lights.map(({ light }) => quoted(ledfx.nameOf(light))))
			}))
	);
</script>

<div role="status" class="grid gap-1 text-sm text-muted-foreground empty:hidden">
	{#each missing as { reason, ...lights } (reason)}<p>{WHY_NOT[reason](lights)}</p>{/each}
</div>
