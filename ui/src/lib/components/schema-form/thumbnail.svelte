<!-- A small picture of one that LedFx has. An icon when LedFx can't show it. -->
<script lang="ts">
	import ImageIcon from '@lucide/svelte/icons/image';
	import { thumbnailUrl } from '$lib/api/address';

	interface Props {
		path: string;
		/** Of the picture: a browser goes on showing what it has for an address. */
		version?: string;
		moving?: boolean;
		/** LedFx can't show it. */
		isMissing?: boolean;
		class?: string;
	}
	let {
		path,
		version,
		moving = false,
		isMissing = $bindable(false),
		class: className
	}: Props = $props();
	const src = $derived(path && thumbnailUrl(path, { moving, version }));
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
		class={['bg-stage object-contain', className]}
		onerror={() => (missing = src)}
	/>
{:else}
	<span class={['grid place-items-center bg-muted', className]}>
		<ImageIcon class="size-5 text-muted-foreground" aria-hidden="true" />
	</span>
{/if}
