<!-- Makes a venue of lights. Its pads are set on its page. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Virtual } from '$lib/api/types';
	import { goTo, router } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NameAndPick from './name-and-pick.svelte';

	let { open = $bindable() }: { open: boolean } = $props();
	const ledfx = useLedFx();

	async function save(name: string, lights: Virtual[]) {
		const from = router.current;
		const id = await ledfx.api.addVenue(
			name,
			lights.map(({ id }) => id)
		);
		goTo({ name: 'venue', id }, { from });
	}
</script>

<NameAndPick
	bind:open
	title={m.shared_new_venue()}
	description={m.new_venue_about()}
	taken={ledfx.venues.map(({ name }) => name)}
	legend={m.shared_lights()}
	items={ledfx.virtuals}
	noteOn={({ id }) => ledfx.venueOf(id)?.name ?? ''}
	none={m.new_venue_none()}
	{save}
/>
