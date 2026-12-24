<!-- A venue: its pads as they lie. Press it to use them. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Venue } from '$lib/api/types';
	import { backgroundOf } from './schema-form/palette';
	import { goTo, href } from '$lib/router.svelte';
	import { listed } from '$lib/text';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NameDialog from './name-dialog.svelte';
	import RemoveDialog from './remove-dialog.svelte';
	import StartCard from './start-card.svelte';

	let { venue }: { venue: Venue } = $props();
	const ledfx = useLedFx();
	let renaming = $state(false);
	let removing = $state(false);
	const others = $derived(
		ledfx.venues.filter((each) => each.id !== venue.id).map(({ name }) => name)
	);

	const summary = $derived(
		listed(venue.lights.map((id) => ledfx.virtual(id)?.name ?? '')) || m.shared_no_lights()
	);
</script>

<StartCard
	name={venue.name}
	{summary}
	to={href({ name: 'venue', id: venue.id })}
	menu={{
		change: () => goTo({ name: 'venue', id: venue.id }),
		rename: () => (renaming = true),
		remove: () => (removing = true)
	}}
>
	<div
		class="grid h-full auto-rows-fr gap-0.5"
		style:grid-template-columns="repeat({venue.columns}, minmax(0, 1fr))"
	>
		{#each venue.pads as pad, i (i)}<div style:background={backgroundOf(pad)}></div>{/each}
	</div>
</StartCard>
<NameDialog
	bind:open={renaming}
	title={m.action_rename_name({ name: venue.name })}
	initial={venue.name}
	taken={others}
	save={async (name) => void (await ledfx.api.updateVenue(venue.id, { name }))}
/>
<RemoveDialog
	bind:open={removing}
	name={venue.name}
	description={m.shared_venue_remove_about()}
	remove={() => ledfx.api.removeVenue(venue.id)}
/>
