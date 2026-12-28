<!-- What Home Assistant has of LedFx once they are connected. -->
<script lang="ts">
	import ExternalLinkIcon from '@lucide/svelte/icons/external-link';
	import type { Integration } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	let { of: integration }: { of: Integration } = $props();
	const ledfx = useLedFx();
	const isConnected = $derived(integration.state === 'connected');
	const count = $derived(ledfx.virtuals.length);

	/** By the names they have there. */
	const entities = $derived([
		[
			count > 1
				? m.home_assistant_entities_lights_count({ count })
				: m.home_assistant_entities_lights(),
			m.home_assistant_entities_lights_use()
		],
		[m.home_assistant_entities_scene_selector(), m.home_assistant_entities_scene_selector_use()],
		[m.home_assistant_entities_audio_selector(), m.home_assistant_entities_audio_selector_use()],
		[m.home_assistant_entities_lights_switch(), m.home_assistant_entities_lights_switch_use()],
		[m.home_assistant_entities_sending(), m.home_assistant_entities_sending_use()]
	]);
</script>

<div class="panel">
	<div class="in-turns px-4 pt-4 text-sm text-muted-foreground md:px-5">
		<p class={{ invisible: !isConnected }}>{m.home_assistant_entities_connected()}</p>
		<p class={{ invisible: isConnected }}>{m.home_assistant_entities_not_connected()}</p>
	</div>
	<dl class="divide-y px-4 text-sm md:px-5">
		{#each entities as [name, use] (name)}
			<div class="py-3">
				<dt class="font-medium">{name}</dt>
				<dd class="text-muted-foreground">{use}</dd>
			</div>
		{/each}
	</dl>
	<div class="border-t p-4 md:px-5">
		<Button
			variant="outline"
			disabled={!isConnected}
			href="https://my.home-assistant.io/redirect/integration/?domain=mqtt"
			target="_blank"
			rel="noreferrer"
		>
			{m.home_assistant_entities_open()}<ExternalLinkIcon />
		</Button>
	</div>
</div>
