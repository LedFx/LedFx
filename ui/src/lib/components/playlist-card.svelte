<!-- A playlist: its scenes side by side. Press it to play or pause it. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Playlist } from '$lib/api/types';
	import * as DropdownMenu from '$lib/components/ui/dropdown-menu';
	import { goTo } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { togglePlaylist } from '$lib/state/toggle-playlist';
	import ConfirmDialog from './confirm-dialog.svelte';
	import ScenePicture from './scene-picture.svelte';
	import StartCard from './start-card.svelte';

	let { playlist }: { playlist: Playlist } = $props();
	const ledfx = useLedFx();

	const MOST_PICTURES = 8;
	const scenes = $derived(
		playlist.every ? ledfx.scenes : playlist.items.flatMap(({ scene }) => ledfx.scene(scene) ?? [])
	);
	function summaryOf({ every, shuffle }: Playlist, count: number): string {
		if (every) return shuffle ? m.playlist_card_every_shuffled() : m.playlist_card_every();
		return shuffle ? m.playlist_card_scenes_shuffled({ count }) : m.playlist_card_scenes({ count });
	}
	const summary = $derived(summaryOf(playlist, scenes.length));
	let removing = $state(false);
</script>

<StartCard
	name={playlist.name}
	{summary}
	current={ledfx.isPlaying(playlist.id)}
	start={() => togglePlaylist(ledfx, playlist.id)}
	failure={m.player_failed()}
>
	<div class="flex h-full gap-0.5">
		{#each scenes.slice(0, MOST_PICTURES) as scene, i (i)}
			<div class="min-w-0 flex-1"><ScenePicture {scene} /></div>
		{/each}
	</div>
	{#snippet menu()}
		<DropdownMenu.Item onSelect={() => goTo({ name: 'playlist', id: playlist.id })}>
			{m.playlist_card_edit()}
		</DropdownMenu.Item>
		<DropdownMenu.Item variant="destructive" onSelect={() => (removing = true)}>
			{m.action_remove_more()}
		</DropdownMenu.Item>
	{/snippet}
</StartCard>
<ConfirmDialog
	bind:open={removing}
	title={m.remove_title({ name: playlist.name })}
	description={m.shared_playlist_remove_about()}
	confirm={() => ledfx.api.removePlaylist(playlist.id)}
/>
