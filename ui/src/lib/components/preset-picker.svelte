<!-- The presets of an effect that runs. Make a new one ({#key}) for another effect. -->
<script lang="ts">
	import { tick } from 'svelte';
	import { m } from '$lib/paraglide/messages.js';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import { toast } from 'svelte-sonner';
	import type { Place, Preset, PresetId } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { colorsOf } from '$lib/schema/look';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { tellSwitchedOff } from '$lib/switched-off';
	import { isSameName } from '$lib/text';
	import LookPicture from './look-picture.svelte';
	import NameDialog from './name-dialog.svelte';
	import PictureTile from './picture-tile.svelte';
	import RemoveDialog from './remove-dialog.svelte';
	import MoreMenu from './more-menu.svelte';

	interface Props {
		place: Place;
		/** The type of the effect. */
		type: string;
		/** Resolves when LedFx has every edit of the settings. */
		settled: () => Promise<void>;
		/** A preset has set all settings. */
		onapplied: () => void;
	}
	let { place, type, settled, onapplied }: Props = $props();
	const ledfx = useLedFx();

	/** Two rows. The settings below must stay in sight. */
	const FEW = 6;

	const reader = $derived(ledfx.presetsOf(type));
	const presets = $derived(reader.list);
	let all = $state(false);
	let starting = $state<Preset>();
	/** The one that was applied last: changes to it can be saved under its name. */
	let last = $state.raw<Preset>();
	/** The one that LedFx named for it. Another, when several are alike. */
	let lastAs = $state.raw<PresetId>();
	let saving = $state(false);
	let updating = $state(false);
	let renaming = $state(false);
	let removing = $state(false);
	/** The one that is being removed. Once it is gone, none of the person's own is chosen. */
	let asked = $state.raw<Preset>();

	const fields = $derived(ledfx.effectFields(type));
	const matching = $derived(ledfx.matchingPreset(place) ?? undefined);
	/** Of several that are alike, the one that was chosen. */
	const now = $derived(matching && matching === lastAs ? last?.id : matching);
	const current = $derived(presets.find(({ id }) => id === now));
	const own = $derived(current && !current.builtin ? current : undefined);
	/** The person's own that was applied last, once the settings are no preset's any more. */
	const changed = $derived(
		current ? undefined : presets.find(({ id, builtin }) => !builtin && id === last?.id)
	);
	// Without colors every preset would have the same picture.
	const pictured = $derived(presets.some(({ effect }) => colorsOf(fields, effect.config)));
	const shown = $derived(all ? presets : presets.slice(0, FEW));

	function remember(preset: Preset | undefined) {
		last = preset;
		lastAs = matching;
	}
	// The one that the effect has as the page opens was applied before.
	$effect(() => {
		if (!last && current) remember(current);
	});
	async function apply(preset: Preset) {
		if (updating) return; // or its settings would be saved in the other one
		starting = preset;
		await attempt(m.shared_not_started({ name: preset.name }), async () => {
			tellSwitchedOff(ledfx, await ledfx.api.applyPreset(place, type, preset.id));
			remember(preset);
			onapplied();
		});
		starting = undefined;
	}

	/** The user's own preset of this name. */
	const named = (name: string) =>
		presets.find((preset) => !preset.builtin && isSameName(preset.name, name));

	async function save(name: string, id = named(name)?.id) {
		const of = type; // the effect that is shown now, not one that starts meanwhile
		// LedFx saves the settings it has.
		await settled();
		// LedFx would take the name as typed now; one that is replaced keeps its own.
		const as = presets.find((preset) => preset.id === id)?.name ?? name;
		const saved = await ledfx.api.savePreset(place, of, as);
		await reader.read();
		remember(saved);
	}
	let heading = $state<HTMLElement>();
	async function update({ id, name }: Preset) {
		if (starting) return;
		updating = true;
		if (await attempt(m.preset_picker_not_saved({ name }), () => save(name, id)))
			toast.success(m.preset_picker_saved({ name }));
		updating = false;
		await tick();
		if (document.activeElement === document.body) heading?.focus(); // its button went
	}
	async function rename(name: string) {
		if (own) await ledfx.api.renamePreset(type, own.id, name);
		await reader.read();
	}
	async function remove() {
		await ledfx.api.removePreset(type, asked!.id);
		await reader.read();
	}
</script>

<section aria-label={m.shared_presets()}>
	<div class="mb-2 flex h-8 items-center justify-end gap-1">
		<h3
			bind:this={heading}
			tabindex="-1"
			class={[
				'mr-auto shrink-0 text-sm text-muted-foreground outline-none',
				changed && 'max-[22rem]:sr-only' // no room for both
			]}
		>
			{m.shared_presets()}
		</h3>
		{#if own}
			<MoreMenu
				name={own.name}
				rename={() => (renaming = true)}
				remove={() => {
					asked = own;
					removing = true;
				}}
			/>
		{:else if changed}
			<!-- In the room that is free, so nothing moves. The end of a long name is cut off. -->
			<Button
				variant="ghost"
				class="min-w-20 shrink"
				title={m.action_update_name({ name: changed.name })}
				disabled={updating}
				onclick={() => update(changed)}
			>
				<span class="truncate">{m.action_update_name({ name: changed.name })}</span>
			</Button>
		{/if}
		<Button variant="ghost" onclick={() => (saving = true)}>
			<PlusIcon />{m.preset_picker_save_as()}
		</Button>
	</div>
	<div class="grid grid-cols-3 gap-2">
		{#each shown as preset (preset.id)}
			<PictureTile
				small
				name={preset.name}
				current={preset === current}
				starting={preset === starting}
				onclick={() => apply(preset)}
			>
				{#if pictured}<LookPicture {type} config={preset.effect.config} class="h-6 w-full" />{/if}
			</PictureTile>
		{/each}
	</div>
	{#if presets.length > FEW}
		<Button
			variant="ghost"
			class="mt-1 w-full text-muted-foreground"
			aria-expanded={all}
			onclick={() => (all = !all)}
		>
			{all ? m.preset_picker_show_fewer() : m.preset_picker_show_all({ count: presets.length })}
		</Button>
	{/if}
</section>

<NameDialog
	bind:open={saving}
	title={m.preset_picker_save_as()}
	description={m.preset_picker_about()}
	initial={last && !last.builtin ? last.name : ''}
	noteOn={(name) => (named(name) ? m.preset_picker_taken() : undefined)}
	action={(name) => (named(name) ? m.action_replace() : m.action_save())}
	{save}
/>
<NameDialog
	bind:open={renaming}
	title={m.action_rename_name({ name: own?.name ?? '' })}
	initial={own?.name}
	taken={presets.filter((each) => !each.builtin && each !== own).map(({ name }) => name)}
	save={rename}
/>
<RemoveDialog
	bind:open={removing}
	name={asked?.name ?? ''}
	description={m.preset_picker_remove_about()}
	{remove}
/>
