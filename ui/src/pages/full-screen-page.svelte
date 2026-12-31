<!-- Nothing but a light's picture. -->
<script lang="ts">
	import type { VirtualId } from '$lib/api/types';
	import FullScreen from '$lib/components/full-screen.svelte';
	import LightPreview from '$lib/components/light-preview.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: VirtualId } = $props();
	const ledfx = useLedFx();
	const light = $derived(ledfx.virtual(id));
</script>

<FullScreen name={light?.name} about={{ name: 'light', id }}>
	{#if light}
		<LightPreview {light} full />
	{:else if ledfx.loaded}
		<NotFoundPage />
	{/if}
</FullScreen>
