<!-- A small picture of one that LedFx has. An icon when LedFx can't show it. -->
<script module lang="ts">
	import { SvelteMap } from 'svelte/reactivity';

	const replaced = new SvelteMap<string, string>();
	/** A browser goes on showing what it has for an address. */
	export function pictureReplaced(path: string): void {
		replaced.set(path, String(Date.now()));
	}
</script>

<script lang="ts">
	import ImageIcon from '@lucide/svelte/icons/image';
	import { thumbnailUrl } from '$lib/api/address';

	let {
		path,
		moving = false,
		class: className
	}: { path: string; moving?: boolean; class?: string } = $props();
	const src = $derived(path && thumbnailUrl(path, { moving, version: replaced.get(path) }));
	let missing = $state<string>();
</script>

{#if src && src !== missing}
	<img
		{src}
		alt=""
		loading="lazy"
		class={['bg-stage object-contain', className]}
		onerror={() => (missing = src)}
	/>
{:else}
	<span class={['grid place-items-center bg-muted', className]}>
		<ImageIcon class="size-5 text-muted-foreground" aria-hidden="true" />
	</span>
{/if}
