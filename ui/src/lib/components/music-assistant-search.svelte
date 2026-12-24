<!-- Music Assistant servers that the network announces. -->
<script lang="ts">
	import type { Settings } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import AddressSearch from './address-search.svelte';

	let { choose }: { choose: (settings: Settings) => void } = $props();
	const ledfx = useLedFx();
</script>

<AddressSearch
	title={m.music_assistant_search_title()}
	about={m.music_assistant_search_about()}
	nothing={m.music_assistant_search_nothing()}
	find={ledfx.api.findMusicAssistants}
	factsOf={({ address, port }) => m.music_assistant_search_at({ address, port: String(port) })}
	settingsOf={({ address, port }) => ({ ip_address: address, port })}
	{choose}
/>
