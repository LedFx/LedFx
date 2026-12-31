<!-- Nothing but a device's picture: whichever of its lights is on, this shows what is on its LEDs. -->
<script lang="ts">
	import type { DeviceId } from '$lib/api/types';
	import DevicePreview from '$lib/components/device-preview.svelte';
	import FullScreen from '$lib/components/full-screen.svelte';
	import { gridOf } from '$lib/layout/device-lights';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	let { id }: { id: DeviceId } = $props();
	const ledfx = useLedFx();
	const device = $derived(ledfx.device(id));
</script>

<FullScreen name={device?.name} about={{ name: 'device', id }}>
	{#if device}
		<DevicePreview {device} grid={gridOf(device, ledfx.lightsOn(device))} full />
	{:else if ledfx.loaded}
		<NotFoundPage />
	{/if}
</FullScreen>
