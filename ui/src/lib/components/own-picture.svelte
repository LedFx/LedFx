<!-- The picture that somebody chose for a scene or a playlist, or what shows without one. -->
<script lang="ts">
	import type { Snippet } from 'svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import Thumbnail from './schema-form/thumbnail.svelte';

	let { path, instead }: { path: string; instead: Snippet } = $props();
	const ledfx = useLedFx();

	/** Another one can take its place under the same path. */
	let version = $state<string>();
	$effect(() => ledfx.onPictureChanged(path, () => (version = String(Date.now()))));
</script>

<!-- LedFx has no copy of some that are on the web, and an old path can lead nowhere. -->
<Thumbnail {path} {version} size={512} class="size-full object-cover" {instead} />
