<!-- A scene's own picture, or what its lights will look like: one stripe per light that it changes. -->
<script lang="ts">
	import type { Scene } from '$lib/api/types';
	import LookPicture from './look-picture.svelte';
	import OwnPicture from './own-picture.svelte';

	let { scene }: { scene: Scene } = $props();
	const looks = $derived(
		scene.virtuals.map((entry) => ({
			id: entry.virtual_id,
			effect: entry.action === 'activate' ? entry.effect : undefined
		}))
	);
</script>

<OwnPicture path={scene.picture}>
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
</OwnPicture>
