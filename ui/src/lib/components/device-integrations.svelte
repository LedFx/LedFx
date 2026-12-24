<!-- What else LedFx can send to a device than its lights' colours: a way there. -->
<script lang="ts">
	import type { Device } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { integrationsFor, toneOf } from '$lib/wled-sound';
	import IntegrationStatus from './integration-status.svelte';
	import StatusText from './status-text.svelte';

	let { device }: { device: Device } = $props();
	const ledfx = useLedFx();
</script>

{#each integrationsFor(ledfx, device) as { id: type, name, summary } (type)}
	{@const added = ledfx.integrations.filter((each) => each.type === type)}
	<section aria-labelledby={type}>
		<h2 id={type} class="mb-3 font-medium">{name}</h2>
		{#if added.length === 0}<p class="mb-2 text-sm">{summary}</p>{/if}
		<ul class="grid gap-1 text-sm">
			{#each added as integration (integration.id)}
				{@const sound = integration.wleds?.find(({ id }) => id === device.id)}
				<li class="flex flex-wrap items-center gap-x-4 gap-y-1">
					<a href={href({ name: 'integration', id: integration.id })} class="text-link">
						{integration.name}
					</a>
					<IntegrationStatus {integration} />
					{#if sound}
						<span class="basis-full"><StatusText tone={toneOf(sound)} text={sound.reason} /></span>
					{/if}
				</li>
			{:else}
				<li>
					<a href={href({ name: 'add-integration', type })} class="text-link">
						{m.device_integrations_set_up()}
					</a>
				</li>
			{/each}
		</ul>
	</section>
{/each}
