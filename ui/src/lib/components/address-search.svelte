<!-- Searches the network for what an integration connects to. Choosing one fills in the form; nothing is saved. -->
<script lang="ts" generics="Found extends { name: string }">
	import { onDestroy } from 'svelte';
	import { toast } from 'svelte-sonner';
	import type { Settings } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import FindPanel from './find-panel.svelte';
	import FoundRow from './found-row.svelte';

	interface Props {
		title: string;
		about: string;
		/** When none was found, which doesn't mean that there is none. */
		nothing: string;
		find: (tell: (found: Found[]) => void, signal: AbortSignal) => Promise<void>;
		factsOf: (found: Found) => string;
		/** What it fills in. */
		settingsOf: (found: Found) => Settings;
		choose: (settings: Settings) => void;
	}
	let { title, about, nothing, find, factsOf, settingsOf, choose }: Props = $props();

	let found = $state.raw<Found[]>();
	const page = new AbortController();
	onDestroy(() => page.abort());

	function use(each: Found) {
		choose(settingsOf(each));
		toast.success(m.address_search_filled());
	}
</script>

<FindPanel
	{title}
	{about}
	{nothing}
	{found}
	keyOf={(each) => JSON.stringify(each)}
	isAside
	search={() => {
		found = [];
		return find((all) => (found = all), page.signal);
	}}
>
	{#snippet row(each)}
		<FoundRow
			name={each.name}
			facts={factsOf(each)}
			action={m.address_search_use()}
			add={async () => use(each)}
		/>
	{/snippet}
</FindPanel>
