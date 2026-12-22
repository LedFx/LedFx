<!-- A venue: its pads as they lie. Press it to use them. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Venue } from '$lib/api/types';
	import * as DropdownMenu from '$lib/components/ui/dropdown-menu';
	import { backgroundOf } from './schema-form/palette';
	import { href } from '$lib/router.svelte';
	import { listed } from '$lib/text';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import ConfirmDialog from './confirm-dialog.svelte';
	import StartCard from './start-card.svelte';

	let { venue }: { venue: Venue } = $props();
	const ledfx = useLedFx();
	let removing = $state(false);

	const summary = $derived(
		listed(venue.lights.map((id) => ledfx.virtual(id)?.name ?? '')) || m.shared_no_lights()
	);
</script>

<StartCard name={venue.name} {summary} to={href({ name: 'venue', id: venue.id })}>
	<div
		class="grid h-full auto-rows-fr gap-0.5"
		style:grid-template-columns="repeat({venue.columns}, minmax(0, 1fr))"
	>
		{#each venue.pads as pad, i (i)}<div style:background={backgroundOf(pad)}></div>{/each}
	</div>
	{#snippet menu()}
		<DropdownMenu.Item variant="destructive" onSelect={() => (removing = true)}>
			{m.action_remove_more()}
		</DropdownMenu.Item>
	{/snippet}
</StartCard>
<ConfirmDialog
	bind:open={removing}
	title={m.remove_title({ name: venue.name })}
	description={m.shared_venue_remove_about()}
	confirm={() => ledfx.api.removeVenue(venue.id)}
/>
