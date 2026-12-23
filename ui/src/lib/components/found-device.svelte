<!-- A device that was found: with a choice about how it is added, if its type has one. -->
<script lang="ts">
	import type { DeviceId, HubId, Settings } from '$lib/api/types';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import FoundRow from './found-row.svelte';
	import SchemaForm from './schema-form/schema-form.svelte';

	interface Props {
		device: { type: string; name: string; hub?: HubId; config: Settings };
		/** Where it is, or what it has. */
		facts: string;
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
		onadded?: (id: DeviceId) => void;
	}
	let { device, facts, id = null, showsKind = false, ignore, keep, onadded }: Props = $props();
	const ledfx = useLedFx();
	const type = $derived(ledfx.deviceType(device.type));

	let added = $state<DeviceId>();
	/** To its light, which wants an effect next. Neither has to be there still. */
	const to = $derived.by(() => {
		const has = ledfx.device((id ?? added)!);
		const light = has && ledfx.virtuals.find(({ device_id }) => device_id === has.id);
		if (light) return href({ name: 'light', id: light.id });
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
			added = (await ledfx.api.addDevice(device.type, config, device.hub)).id;
			onadded?.(added);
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
	{facts}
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
