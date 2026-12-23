<script lang="ts">
	import type { Hub } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import StatusText from './status-text.svelte';

	let { hub }: { hub: Hub } = $props();
	const status = $derived.by(() => {
		if (hub.online) return { tone: 'good', text: m.device_status_online() } as const;
		if (!hub.address) return { tone: 'bad', text: m.hub_status_no_address() } as const;
		if (hub.needsPairing) return { tone: 'bad', text: m.hub_status_needs_pairing() } as const;
		if (hub.trouble) return { tone: 'bad', text: m.device_status_offline() } as const;
		return { tone: 'neutral', text: m.hub_status_connecting() } as const;
	});
</script>

<StatusText {...status} />
