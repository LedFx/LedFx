<!-- The live picture of a device: what all its lights together show on it. -->
<script lang="ts">
	import type { ComponentProps } from 'svelte';
	import type { Device } from '$lib/api/types';
	import { rowsForEveryLed, wireOf, type Grid } from '$lib/layout/device-lights';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { isLit } from './light-preview.svelte';
	import LivePicture from './live-picture.svelte';

	interface Props extends Pick<ComponentProps<typeof LivePicture>, 'large' | 'full' | 'slim'> {
		device: Device;
		grid: Grid;
	}
	let { device, grid, ...size }: Props = $props();
	const ledfx = useLedFx();

	const id = $derived(device.id);
	const wire = $derived(wireOf(grid, device));
	/** LedFx leaves out LEDs that don't fill the rows, and the wire has to find each of them. */
	const rows = $derived(wire ? rowsForEveryLed(device.pixels) : grid.down);
	const of = $derived({ device: id, rows });
	const lights = $derived(ledfx.lightsOn(device));
</script>

<!-- Another device begins anew, as another light does. -->
{#key of}
	<LivePicture
		{of}
		label={m.light_preview_label({ name: device.name })}
		pixels={grid.leds.length}
		rows={grid.down}
		{wire}
		off={lights.some(isLit) ? undefined : m.shared_off()}
		waiting={ledfx.paused ? m.light_preview_ledfx_paused() : undefined}
		{...size}
	/>
{/key}
