<!-- Why something that LedFx has stored has no settings to show. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';

	interface Props {
		what: 'device' | 'integration';
		type: string;
		/** This LedFx has the type, so it is the settings. */
		isKnown: boolean;
	}
	let { what, type, isKnown }: Props = $props();
</script>

<p class="text-sm text-muted-foreground">
	{#if isKnown}
		{what === 'device' ? m.not_usable_device_settings() : m.not_usable_integration_settings()}
	{:else}
		{what === 'device'
			? m.not_usable_device_type({ type })
			: m.not_usable_integration_type({ type })}
	{/if}
</p>
