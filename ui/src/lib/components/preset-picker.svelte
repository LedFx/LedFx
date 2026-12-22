<!-- The presets of a light's running effect. Make a new one ({#key}) for another effect. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import PencilIcon from '@lucide/svelte/icons/pencil';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import type { Preset, PresetId, VirtualId } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { colorsOf } from '$lib/schema/look';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { tellSwitchedOff } from '$lib/switched-off';
	import { isSameName } from '$lib/text';
	import IconButton from './icon-button.svelte';
	import LookPicture from './look-picture.svelte';
	import NameDialog from './name-dialog.svelte';
	import PictureTile from './picture-tile.svelte';
	import ConfirmDialog from './confirm-dialog.svelte';

	interface Props {
		light: VirtualId;
		/** The type of the effect. */
		type: string;
		/** Resolves when LedFx has every edit of the settings. */
		settled: () => Promise<void>;
		/** A preset has set all settings. */
		onapplied: () => void;
	}
	let { light, type, settled, onapplied }: Props = $props();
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
	let renaming = $state(false);
	let removing = $state(false);

	const fields = $derived(ledfx.effectFields(type));
	const matching = $derived(ledfx.virtual(light)?.matching_preset_id ?? undefined);
	/** Of several that are alike, the one that was chosen. */
	const now = $derived(matching && matching === lastAs ? last?.id : matching);
	const current = $derived(presets.find(({ id }) => id === now));
	const own = $derived(current && !current.builtin ? current : undefined);
	// Without colours every preset would have the same picture.
	const pictured = $derived(presets.some(({ effect }) => colorsOf(fields, effect.config)));
	const shown = $derived(all ? presets : presets.slice(0, FEW));

	function remember(preset: Preset | undefined) {
		last = preset;
		lastAs = matching;
	}
	async function apply(preset: Preset) {
		starting = preset;
		await attempt(m.shared_not_started({ name: preset.name }), async () => {
			tellSwitchedOff(ledfx, await ledfx.api.applyPreset(light, type, preset.id));
			remember(preset);
			onapplied();
		});
		starting = undefined;
	}

	/** The user's own preset of this name. */
	const named = (name: string) =>
		presets.find((preset) => !preset.builtin && isSameName(preset.name, name));

	async function save(name: string) {
		// LedFx saves the settings it has.
		await settled();
		// LedFx would take the name as typed now; one that is replaced keeps its own.
		const saved = await ledfx.api.savePreset(light, named(name)?.name ?? name);
		await reader.read();
		remember(saved);
	}
	async function rename(name: string) {
		if (own) await ledfx.api.renamePreset(type, own.id, name);
		await reader.read();
	}
	async function remove() {
		if (own) await ledfx.api.removePreset(type, own.id);
		await reader.read();
	}
</script>

<section aria-label={m.shared_presets()}>
	<div class="mb-2 flex h-8 items-center gap-1">
		<h3 class="mr-auto text-sm text-muted-foreground">{m.shared_presets()}</h3>
		{#if own}
			<IconButton
				label={m.action_rename_name({ name: own.name })}
				title={m.action_rename()}
				icon={PencilIcon}
				onclick={() => (renaming = true)}
			/>
			<IconButton
				label={m.action_remove_name({ name: own.name })}
				title={m.action_remove()}
				icon={Trash2Icon}
				onclick={() => (removing = true)}
			/>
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
	title={m.preset_picker_rename_title()}
	initial={own?.name}
	taken={presets.filter((each) => !each.builtin && each !== own).map(({ name }) => name)}
	save={rename}
/>
<ConfirmDialog
	bind:open={removing}
	title={own ? m.remove_title({ name: own.name }) : m.preset_picker_remove_unnamed()}
	description={m.preset_picker_remove_about()}
	confirm={remove}
/>
