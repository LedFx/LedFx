<!-- MQTT brokers that the network announces. Choosing one fills in the form; nothing is saved. -->
<script lang="ts">
	import { onDestroy } from 'svelte';
	import { toast } from 'svelte-sonner';
	import type { FoundBroker, Settings } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import FindPanel from './find-panel.svelte';
	import FoundRow from './found-row.svelte';

	let { choose }: { choose: (settings: Settings) => void } = $props();
	const ledfx = useLedFx();
	let found = $state.raw<FoundBroker[]>();
	const page = new AbortController();
	onDestroy(() => page.abort());

	/** MQTT's own port, where a Home Assistant's broker most often is. */
	const MQTT_PORT = 1883;

	function use(each: FoundBroker) {
		choose({ ip_address: each.address, port: 'port' in each ? each.port : MQTT_PORT });
		toast.success(m.broker_search_filled());
	}
</script>

<FindPanel
	title={m.broker_search_title()}
	about={m.broker_search_about()}
	nothing={m.broker_search_nothing()}
	{found}
	keyOf={(each) => JSON.stringify(each)}
	isAside
	search={() => {
		found = [];
		return ledfx.api.findBrokers((all) => (found = all), page.signal);
	}}
>
	{#snippet row(each)}
		<FoundRow
			name={each.name}
			facts={each.found === 'broker'
				? m.broker_search_broker({ address: each.address, port: String(each.port) })
				: m.broker_search_home_assistant({ address: each.address, port: String(MQTT_PORT) })}
			action={m.broker_search_use()}
			add={async () => use(each)}
		/>
	{/snippet}
</FindPanel>
