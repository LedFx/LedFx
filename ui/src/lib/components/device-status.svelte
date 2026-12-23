<script lang="ts">
	import type { Device } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import StatusText from './status-text.svelte';

	let { device }: { device: Device } = $props();
	const status = $derived.by(() => {
		if (!device.isLoaded) return { tone: 'bad', text: m.shared_not_usable() } as const;
		if (!device.online) return { tone: 'bad', text: m.device_status_offline() } as const;
		if (device.isSilent) return { tone: 'neutral', text: m.device_status_silent() } as const;
		return { tone: 'good', text: m.device_status_online() } as const;
	});
</script>

<StatusText {...status} />
