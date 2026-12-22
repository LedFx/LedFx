<!-- The devices that a search finds: of every kind that needs nothing typed, or of one that asks a
     server. Each is added when somebody says so. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { onDestroy } from 'svelte';
	import { SvelteMap, SvelteSet } from 'svelte/reactivity';
	import { searchEach } from '$lib/api/v2/jobs';
	import type { DeviceId, FoundDevice, ServerAddress } from '$lib/api/types';
	import { Checkbox } from '$lib/components/ui/checkbox';
	import { Input } from '$lib/components/ui/input';
	import { Label } from '$lib/components/ui/label';
	import { searchable, type Searchable } from '$lib/device-searches';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import FindPanel from './find-panel.svelte';
	import FoundRow from './found-row.svelte';

	/** A type that asks a server. Without one, all kinds that don't. */
	let { server }: { server?: Searchable } = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	const types = $derived(searchable(ledfx.deviceTypes));
	const typeOf = ({ type }: FoundDevice) => types.find(({ id }) => id === type);
	const openRgb = $derived(types.find((type) => type.server));

	/** In the order they were found. */
	const results = new SvelteMap<string, FoundDevice>();
	let searched = $state(false);
	let failures = $state.raw<string[]>([]);
	let address = $state('');
	let port = $state<number | null>(null);
	const page = new AbortController();
	onDestroy(() => page.abort());

	const show = (found: FoundDevice[]) => {
		for (const each of found) results.set(each.key, each);
	};

	async function search() {
		results.clear();
		failures = [];
		searched = true;
		if (server) {
			const where: ServerAddress = {
				...(address.trim() && { ip_address: address.trim() }),
				...(port && { port })
			};
			return ledfx.api.findDevices(server.id, show, page.signal, where);
		}
		await searchEach(
			types.filter((type) => !type.server),
			({ id }) => ledfx.api.findDevices(id, show, page.signal),
			({ name }, reason) => (failures = [...failures, `${name}: ${reason}`])
		);
	}

	/** Those that were added here: a search says what LedFx had while it ran. */
	const added = new SvelteMap<string, DeviceId>();
	const idOf = ({ key, id }: FoundDevice) => ledfx.device((added.get(key) ?? id)!)?.id;
	/** Results whose extra choice is ticked. */
	const ticked = new SvelteSet<string>();

	async function add(found: FoundDevice) {
		const option = typeOf(found)?.option;
		const config =
			option && ticked.has(found.key) ? { ...found.config, [option.key]: true } : found.config;
		const { id } = await ledfx.api.addDevice(found.type, config);
		added.set(found.key, id);
	}
</script>

{#snippet fields()}
	<div class="grid gap-3 sm:grid-cols-[1fr_7rem]">
		<div class="grid content-start gap-1.5">
			<Label for="{uid}-address">{m.find_devices_address()}</Label>
			<Input
				id="{uid}-address"
				bind:value={address}
				aria-describedby="{uid}-hint"
				autocomplete="off"
				autocapitalize="off"
				spellcheck="false"
			/>
			<p id="{uid}-hint" class="text-sm text-muted-foreground">
				{m.find_devices_address_hint()}
			</p>
		</div>
		<div class="grid content-start gap-1.5">
			<Label for="{uid}-port">{m.find_devices_port()}</Label>
			<Input id="{uid}-port" type="number" placeholder="6742" bind:value={port} />
		</div>
	</div>
{/snippet}

<div class="grid min-w-0 gap-3">
	<FindPanel
		title={server ? m.find_devices_server_title({ name: server.name }) : m.find_devices_all_title()}
		about={server ? m.find_devices_openrgb_about() : m.find_devices_all_about()}
		nothing={server ? m.find_devices_openrgb_nothing() : m.find_devices_all_nothing()}
		found={searched ? [...results.values()] : undefined}
		{failures}
		keyOf={({ key }) => key}
		{search}
		children={server ? fields : undefined}
	>
		{#snippet row(device)}
			{const id = $derived(idOf(device))}
			{const option = $derived(typeOf(device)?.option)}
			<FoundRow
				name={device.name}
				kind={server ? undefined : typeOf(device)?.name}
				address={device.address ?? m.find_devices_plugged_in()}
				to={id && href({ name: 'device', id })}
				add={() => add(device)}
			>
				{#if option}
					<Label class="flex min-h-10 items-center gap-2 font-normal">
						<Checkbox
							bind:checked={
								() => ticked.has(device.key),
								(on) => (on ? ticked.add(device.key) : ticked.delete(device.key))
							}
						/>
						{option.label()}
					</Label>
				{/if}
			</FoundRow>
		{/snippet}
	</FindPanel>
	{#if !server && openRgb}
		<p class="text-sm text-muted-foreground">
			<ParaglideMessage message={m.find_devices_inside} inputs={{ name: openRgb.name }}>
				{#snippet link({ children })}
					<a href={href({ name: 'add-device', type: openRgb.id })} class="text-link">
						{@render children?.()}
					</a>
				{/snippet}
			</ParaglideMessage>
		</p>
	{/if}
</div>
