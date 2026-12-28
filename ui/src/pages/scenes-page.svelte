<script lang="ts">
	import PageSection from '$lib/components/page-section.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import GridIcon from '@lucide/svelte/icons/grid-2x2';
	import PartyIcon from '@lucide/svelte/icons/party-popper';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import type { Snippet } from 'svelte';
	import type { Playlist, Scene } from '$lib/api/types';
	import EmptyState from '$lib/components/empty-state.svelte';
	import NewPlaylist from '$lib/components/new-playlist.svelte';
	import Player from '$lib/components/player.svelte';
	import PlaylistCard from '$lib/components/playlist-card.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import SaveScene from '$lib/components/save-scene.svelte';
	import SceneCard from '$lib/components/scene-card.svelte';
	import { Button } from '$lib/components/ui/button';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { keptOrder } from '$lib/text';

	const ledfx = useLedFx();
	const [scenesInOrder, playlistsInOrder] = [keptOrder<Scene>(), keptOrder<Playlist>()];
	const scenes = $derived(scenesInOrder(ledfx.scenes));
	const playlists = $derived(playlistsInOrder(ledfx.playlists));
	let saving = $state(false);
	let making = $state(false);
</script>

<PageHeader title={m.page_scenes()} summary={m.scenes_page_about()}>
	{#if scenes.length > 0}
		<Button variant="ghost" size="lg" class="text-muted-foreground" href={href({ name: 'live' })}>
			<PartyIcon />{m.page_live()}
		</Button>
	{/if}
	<Button variant="ghost" size="lg" class="text-muted-foreground" href={href({ name: 'venues' })}>
		<GridIcon />{m.page_venues()}
	</Button>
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
{#snippet playlistCard(playlist: Playlist)}<PlaylistCard {playlist} />{/snippet}

<Player />
{#if scenes.length > 0}
	<h2 class="sr-only">{m.scenes_page_your()}</h2>
	{@render cards(scenes, sceneCard)}
{:else}
	<EmptyState title={m.scenes_page_no_scenes()}>
		{m.scenes_page_no_scenes_about()}
	</EmptyState>
{/if}

<PageSection title={m.scenes_page_playlists()} class="mt-10">
	{#snippet actions()}
		{#if scenes.length > 0}
			<Button variant="outline" size="lg" onclick={() => (making = true)}>
				<PlusIcon />{m.shared_new_playlist()}
			</Button>
		{/if}
	{/snippet}
	{#if playlists.length > 0}
		{@render cards(playlists, playlistCard)}
	{:else}
		<EmptyState title={m.scenes_page_no_playlists()}>
			{scenes.length > 0 ? m.scenes_page_playlists_about() : m.scenes_page_playlists_need_scene()}
		</EmptyState>
	{/if}
</PageSection>

<SaveScene bind:open={saving} />
<NewPlaylist bind:open={making} />
