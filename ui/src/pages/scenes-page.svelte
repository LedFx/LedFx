<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import type { Snippet } from 'svelte';
	import type { Playlist, Scene, Venue } from '$lib/api/types';
	import EmptyState from '$lib/components/empty-state.svelte';
	import NewVenue from '$lib/components/new-venue.svelte';
	import VenueCard from '$lib/components/venue-card.svelte';
	import NewPlaylist from '$lib/components/new-playlist.svelte';
	import Player from '$lib/components/player.svelte';
	import PlaylistCard from '$lib/components/playlist-card.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import SaveScene from '$lib/components/save-scene.svelte';
	import SceneCard from '$lib/components/scene-card.svelte';
	import { Button } from '$lib/components/ui/button';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';

	const ledfx = useLedFx();
	const scenes = $derived(ledfx.scenes.toSorted(byName));
	const playlists = $derived(ledfx.playlists.toSorted(byName));
	let saving = $state(false);
	const venues = $derived(ledfx.venues.toSorted(byName));
	let making = $state<'playlist' | 'venue'>();
</script>

<PageHeader title={m.page_scenes()} summary={m.scenes_page_about()}>
	{#if ledfx.virtuals.length > 0}
		<Button size="lg" onclick={() => (saving = true)}><PlusIcon />{m.shared_save_scene()}</Button>
	{/if}
</PageHeader>

{#snippet cards<Item extends { id: string }>(items: Item[], card: Snippet<[Item]>)}
	<ul class="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
		{#each items as item (item.id)}
			<li>{@render card(item)}</li>
		{/each}
	</ul>
{/snippet}
{#snippet sceneCard(scene: Scene)}<SceneCard {scene} />{/snippet}
{#snippet venueCard(venue: Venue)}<VenueCard {venue} />{/snippet}
{#snippet playlistCard(playlist: Playlist)}<PlaylistCard {playlist} />{/snippet}

{#snippet section<Item extends { id: string }>(
	title: string,
	action: string,
	make: () => void,
	items: Item[],
	card: Snippet<[Item]>,
	about: string,
	none: string
)}
	<section aria-label={title} class="mt-10">
		<div class="mb-4 flex flex-wrap items-center justify-between gap-2">
			<h2 class="text-lg font-semibold tracking-tight">{title}</h2>
			<Button variant="outline" size="lg" onclick={make}><PlusIcon />{action}</Button>
		</div>
		{#if items.length > 0}
			{@render cards(items, card)}
		{:else}
			<EmptyState title={none}>{about}</EmptyState>
		{/if}
	</section>
{/snippet}

<Player />
{#if scenes.length > 0}
	<h2 class="sr-only">{m.scenes_page_your()}</h2>
	{@render cards(scenes, sceneCard)}
	{@render section(
		m.scenes_page_playlists(),
		m.shared_new_playlist(),
		() => (making = 'playlist'),
		playlists,
		playlistCard,
		m.scenes_page_playlists_about(),
		m.scenes_page_no_playlists()
	)}
{:else}
	<EmptyState title={m.scenes_page_no_scenes()}>
		{m.scenes_page_no_scenes_about()}
	</EmptyState>
{/if}

{#if ledfx.virtuals.length > 0}
	{@render section(
		m.scenes_page_venues(),
		m.shared_new_venue(),
		() => (making = 'venue'),
		venues,
		venueCard,
		m.scenes_page_venues_about(),
		m.scenes_page_no_venues()
	)}
{/if}

<SaveScene bind:open={saving} />
<NewPlaylist
	bind:open={() => making === 'playlist', (open) => (making = open ? 'playlist' : undefined)}
/>
<NewVenue bind:open={() => making === 'venue', (open) => (making = open ? 'venue' : undefined)} />
