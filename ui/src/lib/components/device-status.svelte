<script lang="ts">
	import type { Device } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import StatusText from './status-text.svelte';

	let { device }: { device: Device } = $props();
	const text = $derived(
		!device.isLoaded
			? m.shared_not_usable()
			: device.online
				? m.device_status_online()
				: m.device_status_offline()
	);
</script>

<StatusText tone={device.online ? 'good' : 'bad'} {text} />
