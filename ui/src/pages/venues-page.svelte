<script lang="ts">
	import PlusIcon from '@lucide/svelte/icons/plus';
	import type { Venue } from '$lib/api/types';
	import EmptyState from '$lib/components/empty-state.svelte';
	import NewVenue from '$lib/components/new-venue.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import VenueCard from '$lib/components/venue-card.svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { keptOrder } from '$lib/text';

	const ledfx = useLedFx();
	const inOrder = keptOrder<Venue>();
	const venues = $derived(inOrder(ledfx.venues));
	let making = $state(false);
</script>

<PageHeader
	back={{ to: href({ name: 'scenes' }), label: m.page_scenes() }}
	title={m.page_venues()}
	summary={m.venues_page_about()}
>
	{#if ledfx.virtuals.length > 0}
		<Button size="lg" onclick={() => (making = true)}><PlusIcon />{m.shared_new_venue()}</Button>
	{/if}
</PageHeader>

{#if venues.length > 0}
	<h2 class="sr-only">{m.venues_page_yours()}</h2>
	<ul class="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
		{#each venues as venue (venue.id)}
			<li><VenueCard {venue} /></li>
		{/each}
	</ul>
{:else}
	<EmptyState title={m.venues_page_none()}>
		{#if ledfx.virtuals.length > 0}
			{m.venues_page_none_about()}
		{:else}
			{m.venues_page_needs_light()}
			<a href={href({ name: 'add-device' })} class="text-link">{m.page_add_device()}</a>
		{/if}
	</EmptyState>
{/if}

<NewVenue bind:open={making} />
