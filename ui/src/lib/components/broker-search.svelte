<!-- MQTT brokers that the network announces. -->
<script lang="ts">
	import type { FoundBroker, Settings } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import AddressSearch from './address-search.svelte';

	let { choose }: { choose: (settings: Settings) => void } = $props();
	const ledfx = useLedFx();

	/** MQTT's own port, where a Home Assistant's broker most often is. */
	const MQTT_PORT = 1883;

	const factsOf = (each: FoundBroker) =>
		each.found === 'broker'
			? m.broker_search_broker({ address: each.address, port: String(each.port) })
			: m.broker_search_home_assistant({ address: each.address, port: String(MQTT_PORT) });
	const settingsOf = (each: FoundBroker) => ({
		ip_address: each.address,
		port: 'port' in each ? each.port : MQTT_PORT
	});
</script>

<AddressSearch
	title={m.broker_search_title()}
	about={m.broker_search_about()}
	nothing={m.broker_search_nothing()}
	find={ledfx.api.findBrokers}
	{factsOf}
	{settingsOf}
	{choose}
/>
