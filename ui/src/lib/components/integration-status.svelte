<!-- Whether an integration is connected, or listens. -->
<script lang="ts">
	import type { Integration } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import StatusText from './status-text.svelte';

	let { integration }: { integration: Integration } = $props();

	/** Others send to it. LedFx can't tell whether anybody is there. */
	const listens = $derived(integration.config.bind_address !== undefined);
	const SHOWN = $derived({
		off: { tone: 'neutral', text: m.shared_off() },
		connecting: {
			tone: 'neutral',
			text: listens ? m.integration_status_starting() : m.integration_status_connecting()
		},
		connected: {
			tone: 'good',
			text: listens ? m.integration_status_listening() : m.integration_status_connected()
		},
		failed: {
			tone: 'bad',
			text: listens ? m.integration_status_not_listening() : m.integration_status_failed()
		}
	} as const);
	/** LedFx goes on trying while it says why it can't. */
	const shown = $derived(
		SHOWN[integration.state === 'connecting' && integration.trouble ? 'failed' : integration.state]
	);
</script>

{#if integration.isLoaded}
	<StatusText {...shown} />
{:else}
	<StatusText tone="bad" text={m.shared_not_usable()} />
{/if}
