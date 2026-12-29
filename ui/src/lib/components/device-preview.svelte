<!-- What a device gets, live: of all its lights together, in the order of its LEDs. -->
<script lang="ts">
	import type { ComponentProps } from 'svelte';
	import type { Device } from '$lib/api/types';
	import { rowsOf } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import LivePicture from './live-picture.svelte';

	interface Props extends Pick<ComponentProps<typeof LivePicture>, 'large' | 'slim'> {
		device: Device;
	}
	let { device, ...size }: Props = $props();
	const ledfx = useLedFx();

	const id = $derived(device.id);
	const of = $derived({ device: id });
	const lights = $derived(ledfx.lightsOn(device));
	const own = $derived(lights.find(({ device_id }) => device_id === id));
</script>

{#key of}
	<LivePicture
		{of}
		label={m.device_preview_label({ name: device.name })}
		pixels={device.pixels}
		rows={own ? rowsOf(own) : 1}
		off={lights.some(({ active }) => active) ? undefined : m.shared_off()}
		waiting={ledfx.paused ? m.light_preview_ledfx_paused() : undefined}
		{...size}
	/>
{/key}
