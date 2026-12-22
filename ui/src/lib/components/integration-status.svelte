<!-- Whether an integration is connected. -->
<script lang="ts">
	import type { Integration } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import StatusText from './status-text.svelte';

	let { integration }: { integration: Integration } = $props();

	const SHOWN = {
		off: { tone: 'neutral', text: m.shared_off() },
		connecting: { tone: 'neutral', text: m.integration_status_connecting() },
		connected: { tone: 'good', text: m.integration_status_connected() },
		failed: { tone: 'bad', text: m.integration_status_failed() }
	} as const;
</script>

{#if integration.isLoaded}
	<StatusText {...SHOWN[integration.state]} />
{:else}
	<StatusText tone="bad" text={m.shared_not_usable()} />
{/if}
