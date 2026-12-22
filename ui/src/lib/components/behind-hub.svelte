<!-- What is behind a bridge or a server: its areas or devices, each to add. LedFx asks it each time. -->
<script lang="ts">
	import type { Behind, Hub } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import FindPanel from './find-panel.svelte';
	import FoundDevice from './found-device.svelte';
	import FoundRow from './found-row.svelte';

	let { hub }: { hub: Hub } = $props();
	const ledfx = useLedFx();
	const type = $derived(ledfx.hubType(hub.type));

	let behind = $state.raw<Behind[]>();
	/** Each answer has rows of its own: LedFx knows better what was added than the rows before. */
	let round = 0;
	const look = async () => {
		try {
			behind = await ledfx.api.behind(hub.id);
			round++;
		} catch (error) {
			behind = undefined; // it may all be gone
			throw error;
		}
	};

	const facts = ({ lights, leds, isTaken }: Behind) =>
		[
			lights === null ? m.behind_hub_leds({ count: leds }) : m.behind_hub_lights({ count: lights }),
			...(isTaken ? [m.behind_hub_taken()] : [])
		].join(' · ');
</script>

<FindPanel
	title={m.behind_hub_title()}
	about={type?.summary ?? ''}
	nothing={type?.nothingBehind ?? ''}
	found={behind}
	keyOf={({ key }) => `${round} ${key}`}
	search={look}
	searchesAtOnce
	isAside
	again={m.behind_hub_look_again()}
>
	{#snippet row(each)}
		{#if each.device}
			<FoundDevice device={each.device} facts={facts(each)} id={each.id} />
		{:else}
			<FoundRow name={each.name} facts={facts(each)}>
				<p class="mt-1 text-muted-foreground">{each.whyNot}</p>
			</FoundRow>
		{/if}
	{/snippet}
</FindPanel>
