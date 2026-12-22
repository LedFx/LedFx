<!-- The devices that a search finds: of every kind whose search takes nothing, or of one that takes
     something, such as the address of a server. Each is added when somebody says so. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { onDestroy } from 'svelte';
	import { SvelteMap } from 'svelte/reactivity';
	import { searchEach } from '$lib/api/v2/jobs';
	import type { DeviceType } from '$lib/api/v2/schemas';
	import type { DeviceId, FoundDevice, Settings } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { inWords } from '$lib/text';
	import FindPanel from './find-panel.svelte';
	import FoundRow from './found-row.svelte';
	import SchemaForm from './schema-form/schema-form.svelte';

	/** A type whose search takes something. Without one, all kinds whose search takes nothing. */
	let { only }: { only?: DeviceType } = $props();
	const ledfx = useLedFx();

	const discoverable = $derived(ledfx.deviceTypes.filter((type) => type.discoverable));
	const together = $derived(discoverable.filter((type) => !type.search));
	const ownSearch = $derived(discoverable.filter((type) => type.search));
	const typeOf = ({ type }: FoundDevice) => discoverable.find(({ id }) => id === type);

	/** In the order they were found. */
	const results = new SvelteMap<string, FoundDevice>();
	let searched = $state(false);
	let failures = $state.raw<string[]>([]);
	/** What was typed for the search. */
	let takes = $state<Settings>({});
	const page = new AbortController();
	onDestroy(() => page.abort());

	const show = (found: FoundDevice[]) => {
		for (const each of found) results.set(each.key, each);
	};

	function type(key: string, value: unknown) {
		const entered = typeof value === 'string' ? value.trim() : value;
		// Left empty, LedFx takes its default.
		if (entered === undefined || entered === '') delete takes[key];
		else takes[key] = entered;
	}

	async function search() {
		results.clear();
		failures = [];
		searched = true;
		if (only) return ledfx.api.findDevices(only.id, show, page.signal, $state.snapshot(takes));
		await searchEach(
			together,
			({ id }) => ledfx.api.findDevices(id, show, page.signal),
			({ name }, reason) => (failures = [...failures, `${name}: ${reason}`])
		);
	}

	/** Those that were added here: a search says what LedFx had while it ran. */
	const added = new SvelteMap<string, DeviceId>();
	const idOf = ({ key, id }: FoundDevice) => ledfx.device((added.get(key) ?? id)!)?.id;
	/** What was chosen beside a result, by its key. */
	const chosen = new SvelteMap<string, Settings>();
	function askedOf(found: FoundDevice) {
		const type = typeOf(found);
		return ledfx.fieldsOf(type).filter(({ key }) => type?.askWhenAdding.includes(key));
	}

	async function add(found: FoundDevice) {
		const config = { ...found.config, ...chosen.get(found.key) };
		const { id } = await ledfx.api.addDevice(found.type, config);
		added.set(found.key, id);
	}
</script>

{#snippet fields()}
	<SchemaForm
		fields={ledfx.fieldsOf(only!.search)}
		sources={ledfx.sources}
		values={takes}
		onchange={type}
	/>
{/snippet}

<div class="grid min-w-0 gap-3">
	{#if only || together.length > 0}
		<FindPanel
			title={only ? m.find_devices_one_title({ name: only.name }) : m.find_devices_all_title()}
			about={only
				? (only.search?.about ?? m.find_devices_one_about({ name: only.name }))
				: m.find_devices_all_about({ names: inWords(together.map(({ name }) => name)) })}
			nothing={only
				? m.find_devices_one_nothing({ name: only.name })
				: m.find_devices_all_nothing()}
			found={searched ? [...results.values()] : undefined}
			{failures}
			keyOf={({ key }) => key}
			{search}
			children={only ? fields : undefined}
		>
			{#snippet row(device)}
				{const id = $derived(idOf(device))}
				{const asked = $derived(askedOf(device))}
				<FoundRow
					name={device.name}
					kind={only ? undefined : typeOf(device)?.name}
					address={device.address ?? m.find_devices_plugged_in()}
					to={id && href({ name: 'device', id })}
					add={() => add(device)}
				>
					{#if asked.length > 0}
						<div class="mt-2">
							<SchemaForm
								fields={asked}
								sources={ledfx.sources}
								values={chosen.get(device.key) ?? {}}
								onchange={(key, value) =>
									chosen.set(device.key, { ...chosen.get(device.key), [key]: value })}
							/>
						</div>
					{/if}
				</FoundRow>
			{/snippet}
		</FindPanel>
	{/if}
	{#if !only}
		{#each ownSearch as { id, name } (id)}
			<p class="text-sm text-muted-foreground">
				<ParaglideMessage message={m.find_devices_own} inputs={{ name }}>
					{#snippet link({ children })}
						<a href={href({ name: 'add-device', type: id })} class="text-link">
							{@render children?.()}
						</a>
					{/snippet}
				</ParaglideMessage>
			</p>
		{/each}
	{/if}
</div>
