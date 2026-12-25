<!-- Adds a bridge or a server, whose devices can be chosen after that. -->
<script lang="ts">
	import PageSection from './page-section.svelte';
	import type { HubType, Settings } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href, router } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';
	import FoundList from './found-list.svelte';
	import PairDialog from './pair-dialog.svelte';
	import SettingsForm from './settings-form.svelte';

	let { type }: { type: HubType } = $props();
	const ledfx = useLedFx();
	const known = $derived(ledfx.hubs.filter((hub) => hub.type === type.id).toSorted(byName));
	const fields = $derived(ledfx.fieldsOf(type));
	let pairing = $state<PairDialog>();

	async function add(config: Settings) {
		const from = router.current;
		const id = await ledfx.api.addHub(type.id, config);
		goTo({ name: 'hub', id }, { replace: true, from });
	}
</script>

{#if known.length > 0}
	<PageSection title={m.add_hub_known()}>
		<ul class="divide-y overflow-hidden panel">
			{#each known as { id, name, address } (id)}
				<li>
					<a
						href={href({ name: 'hub', id })}
						class="block px-4 py-2 text-sm hover:bg-accent focus-visible:bg-accent"
					>
						<span class="block font-medium">{name}</span>
						<span class="block text-muted-foreground">{address}</span>
					</a>
				</li>
			{/each}
		</ul>
	</PageSection>
{/if}
<FoundList onlyOffers type={type.id} />
{#if type.canAdd}
	{#if type.about}<p class="text-sm">{type.about}</p>{/if}
	<SettingsForm label={m.shared_server_settings()} action={m.action_add()} {fields} save={add} />
{:else}
	<p class="text-sm">{m.add_hub_pairs({ hub: type.word })}</p>
	<!-- What was typed stays: nobody may press the button in time. -->
	<SettingsForm
		label={m.shared_connection()}
		action={m.action_add()}
		fields={fields.filter(({ key }) => key === 'address')}
		keeps
		save={async ({ address }) => pairing!.pair({ type: 'hue', address: address as string })}
	/>
	<PairDialog bind:this={pairing} />
{/if}
