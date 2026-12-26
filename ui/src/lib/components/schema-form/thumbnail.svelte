<!-- A small picture of one that LedFx has. An icon, or what is given for it, when LedFx can't show it. -->
<script lang="ts">
	import ImageIcon from '@lucide/svelte/icons/image';
	import type { Snippet } from 'svelte';
	import { thumbnailUrl } from '$lib/api/address';
	import { cn } from '$lib/utils';

	interface Props {
		path: string;
		/** Of the picture: a browser goes on showing what it has for an address. */
		version?: string;
		moving?: boolean;
		/** Of its longer side, in pixels. */
		size?: number;
		/** LedFx can't show it. */
		isMissing?: boolean;
		class?: string;
		/** Shows in its place when LedFx can't show it, or when there is no path. */
		instead?: Snippet;
	}
	let {
		path,
		version,
		moving = false,
		size,
		isMissing = $bindable(false),
		class: className,
		instead
	}: Props = $props();
	const src = $derived(path && thumbnailUrl(path, { size, moving, version }));
	let missing = $state<string>();
	$effect(() => {
		isMissing = !!src && src === missing;
	});
</script>

{#if src && src !== missing}
	<img
		{src}
		alt=""
		loading="lazy"
		class={cn('bg-stage object-contain', className)}
		onerror={() => (missing = src)}
	/>
{:else if instead}
	{@render instead()}
{:else}
	<span class={['grid place-items-center bg-muted', className]}>
		<ImageIcon class="size-5 text-muted-foreground" aria-hidden="true" />
	</span>
{/if}
