<!-- A scene's own picture, or what its lights will look like: one stripe per light that it changes. -->
<script lang="ts">
	import type { Scene } from '$lib/api/types';
	import LookPicture from './look-picture.svelte';
	import Thumbnail from './schema-form/thumbnail.svelte';

	interface Props {
		scene: Scene;
		/** Of its own picture, where that is known. */
		version?: string;
	}
	let { scene, version }: Props = $props();
	const looks = $derived(
		scene.virtuals.map((entry) => ({
			id: entry.virtual_id,
			effect: entry.action === 'activate' ? entry.effect : undefined
		}))
	);
</script>

<!-- LedFx has no copy of some that are on the web, and an old path can lead nowhere. -->
<Thumbnail path={scene.picture} {version} size={512} class="size-full object-cover">
	{#snippet instead()}
		<div class="flex h-full flex-col gap-0.5">
			{#each looks as { id, effect } (id)}
				{#if effect}
					<LookPicture type={effect.type} config={effect.config} class="min-h-0 w-full flex-1" />
				{:else}
					<span class="min-h-0 w-full flex-1"></span>
				{/if}
			{/each}
		</div>
	{/snippet}
</Thumbnail>
