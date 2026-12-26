<!-- Makes a playlist of scenes. Their order and times are set on its page. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Scene } from '$lib/api/types';
	import { goTo, router } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';
	import NameAndPick from './name-and-pick.svelte';

	let { open = $bindable() }: { open: boolean } = $props();
	const ledfx = useLedFx();

	async function save(name: string, scenes: Scene[]) {
		const from = router.current;
		const items = scenes.map(({ id }) => ({ scene: id, seconds: null }));
		const id = await ledfx.api.savePlaylist({ name, items });
		goTo({ name: 'playlist', id }, { from });
	}
</script>

<NameAndPick
	bind:open
	title={m.shared_new_playlist()}
	description={m.new_playlist_about()}
	taken={ledfx.playlists.map(({ name }) => name)}
	legend={m.shared_scenes()}
	items={ledfx.scenes.toSorted(byName)}
	noteOn={({ virtuals: { length } }) => m.new_playlist_lights({ count: length })}
	none={m.new_playlist_none()}
	{save}
/>
