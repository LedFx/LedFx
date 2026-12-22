<!-- What LedFx is connected to besides lights. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';
	import IntegrationStatus from './integration-status.svelte';
	import IntegrationSwitch from './integration-switch.svelte';

	const ledfx = useLedFx();
	const integrations = $derived(ledfx.integrations.toSorted(byName));
</script>

<ul class="divide-y overflow-hidden panel">
	{#each integrations as integration (integration.id)}
		<li
			class="relative flex items-center gap-4 p-4 focus-within:bg-accent/40 hover:bg-accent/40 md:px-5"
		>
			<div class="min-w-0 flex-1">
				<h3 class="truncate text-sm font-medium">
					<!-- The link covers the row; the switch lies above it. -->
					<a
						href={href({ name: 'integration', id: integration.id })}
						class="outline-none after:absolute after:inset-0"
					>
						{integration.name}
					</a>
				</h3>
				<IntegrationStatus {integration} />
			</div>
			{#if integration.isLoaded}<IntegrationSwitch {integration} class="relative" />{/if}
		</li>
	{:else}
		<li class="p-4 text-sm text-muted-foreground md:px-5">
			{m.integration_list_empty()}
		</li>
	{/each}
</ul>
