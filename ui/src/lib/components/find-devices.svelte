<!-- A search that takes something, such as the address of a server. Each device it finds is added when
     somebody says so. -->
<script lang="ts">
	import { onDestroy } from 'svelte';
	import type { DeviceType } from '$lib/api/v2/schemas';
	import type { FoundDevice, Settings } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import FindPanel from './find-panel.svelte';
	import FoundDeviceRow from './found-device.svelte';
	import SchemaForm from './schema-form/schema-form.svelte';

	let { type }: { type: DeviceType } = $props();
	const ledfx = useLedFx();

	/** In the order they were found. Undefined until the first search. */
	let found = $state.raw<FoundDevice[]>();
	/** What was typed for the search. */
	let takes = $state<Settings>({});
	const page = new AbortController();
	onDestroy(() => page.abort());

	function enter(key: string, value: unknown) {
		const entered = typeof value === 'string' ? value.trim() : value;
		// Left empty, LedFx takes its default.
		if (entered === undefined || entered === '') delete takes[key];
		else takes[key] = entered;
	}

	async function search() {
		found = [];
		await ledfx.api.findDevices(
			type.id,
			(all) => (found = all),
			page.signal,
			$state.snapshot(takes)
		);
	}
</script>

<FindPanel
	title={m.find_devices_title({ name: type.name })}
	about={type.search?.about ?? m.find_devices_about({ name: type.name })}
	nothing={m.find_devices_nothing({ name: type.name })}
	{found}
	keyOf={({ key }) => key}
	{search}
>
	<SchemaForm
		fields={ledfx.fieldsOf(type.search)}
		sources={ledfx.sources}
		values={takes}
		onchange={enter}
	/>
	{#snippet row(device)}
		<FoundDeviceRow {device} id={device.id} />
	{/snippet}
</FindPanel>
