<!-- A playlist: its scenes side by side. Press it to play or pause it. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Playlist } from '$lib/api/types';
	import { goTo } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { togglePlaylist } from '$lib/state/toggle-playlist';
	import NameDialog from './name-dialog.svelte';
	import RemoveDialog from './remove-dialog.svelte';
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
	let renaming = $state(false);
	let removing = $state(false);
	const others = $derived(
		ledfx.playlists.filter((each) => each.id !== playlist.id).map(({ name }) => name)
	);
</script>

<StartCard
	name={playlist.name}
	{summary}
	current={ledfx.isPlaying(playlist.id)}
	start={() => togglePlaylist(ledfx, playlist.id)}
	failure={m.player_failed()}
	menu={{
		change: () => goTo({ name: 'playlist', id: playlist.id }),
		rename: () => (renaming = true),
		remove: () => (removing = true)
	}}
>
	<div class="flex h-full gap-0.5">
		{#each scenes.slice(0, MOST_PICTURES) as scene, i (i)}
			<div class="min-w-0 flex-1"><ScenePicture {scene} /></div>
		{/each}
	</div>
</StartCard>
<NameDialog
	bind:open={renaming}
	title={m.action_rename_name({ name: playlist.name })}
	initial={playlist.name}
	taken={others}
	save={async (name) => void (await ledfx.api.savePlaylist({ name }, playlist.id))}
/>
<RemoveDialog
	bind:open={removing}
	name={playlist.name}
	description={m.shared_playlist_remove_about()}
	remove={() => ledfx.api.removePlaylist(playlist.id)}
/>
