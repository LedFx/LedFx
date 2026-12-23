<!-- Removes a device, after LedFx said what goes with it. -->
<script lang="ts">
	import type { ComponentProps } from 'svelte';
	import type { Device } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { removalSentences } from '$lib/removal';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import RemovalList from './removal-list.svelte';
	import RemoveButton from './remove-button.svelte';

	interface Props {
		device: Device;
		next?: ComponentProps<typeof RemoveButton>['next'];
	}
	let { device, next = { name: 'devices' } }: Props = $props();
	const ledfx = useLedFx();
	// Not the device itself: each reading of the store would ask again.
	const id = $derived(device.id);
</script>

<RemoveButton
	name={device.name}
	description={m.remove_device_about()}
	remove={() => ledfx.api.removeDevice(id)}
	{next}
>
	<RemovalList
		sentences={ledfx.api
			.deviceRemoval(id)
			.then((removal) =>
				removalSentences(removal, ledfx.nameOf, (light) => ledfx.virtual(light)?.device_id === id)
			)}
	/>
</RemoveButton>
