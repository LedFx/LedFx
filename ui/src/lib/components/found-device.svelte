<!-- A device that was found: with a choice about how it is added, if its type has one. -->
<script lang="ts">
	import type { DeviceId, Settings, VirtualId } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import FoundRow from './found-row.svelte';
	import SchemaForm from './schema-form/schema-form.svelte';

	interface Props {
		device: { type: string; name: string; address: string | null; config: Settings };
		/** The device that LedFx has for it. */
		id?: DeviceId | null;
		/** Say what kind it is. */
		showsKind?: boolean;
		ignore?: () => Promise<void>;
		/**
		 * True from the press of its button on, false when LedFx refused it: LedFx can tell that it has
		 * it before it answers, and the row stays to say so.
		 */
		keep?: (kept: boolean) => void;
	}
	let { device, id = null, showsKind = false, ignore, keep }: Props = $props();
	const ledfx = useLedFx();
	const type = $derived(ledfx.deviceType(device.type));

	let added = $state<{ id: DeviceId; light: VirtualId | null }>();
	/** To its light, which wants an effect next. Neither has to be there still. */
	const to = $derived.by(() => {
		const light = added?.light && ledfx.virtual(added.light);
		if (light) return href({ name: 'light', id: light.id });
		const has = ledfx.device((added?.id ?? id)!);
		return has && href({ name: 'device', id: has.id });
	});

	const asked = $derived(
		ledfx.fieldsOf(type).filter(({ key }) => type?.askWhenAdding.includes(key))
	);
	let chosen = $state<Settings>({});

	async function add() {
		const config = { ...device.config, ...$state.snapshot(chosen) };
		keep?.(true);
		try {
			added = await ledfx.api.addDevice(device.type, config);
		} catch (error) {
			keep?.(false);
			throw error;
		}
	}

	let row = $state<FoundRow>();
	/** Adds it, as its button does. */
	export const press = async () => row?.press();
</script>

<FoundRow
	bind:this={row}
	name={device.name}
	kind={showsKind ? type?.name : undefined}
	address={device.address ?? m.find_devices_plugged_in()}
	{to}
	{add}
	{ignore}
>
	{#if asked.length > 0}
		<div class="mt-2">
			<SchemaForm
				fields={asked}
				sources={ledfx.sources}
				values={chosen}
				onchange={(key, value) => (chosen[key] = value)}
			/>
		</div>
	{/if}
</FoundRow>
