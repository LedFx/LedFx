<!-- Which settings of an effect every light offers that runs it. The others stay as they are made. -->
<script lang="ts">
	import * as looks from '$lib/builder/look';
	import type { Look } from '$lib/builder/look';
	import Checklist from '$lib/components/checklist.svelte';
	import ConfirmDialog from '$lib/components/confirm-dialog.svelte';
	import { keepFocus } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import { valueAt, type Setting } from './stack';

	interface Props {
		open: boolean;
		look: Look;
		/** Of all layers, from the top down. */
		settings: readonly Setting[];
		/** Of the layers, by their keys. */
		names: ReadonlyMap<string, string>;
		onchoose: (look: Look) => void;
	}
	let { open = $bindable(), look, settings, names, onchoose }: Props = $props();

	const hasFormula = ({ layer, place, field }: Setting) => {
		const value = valueAt(layer, place.part, field.key);
		return value !== undefined && looks.isFormula(value);
	};
	/** A layer's switch and the side of its mask are in the list of layers, unless the effect opens them. */
	const isOffered = ({ place }: Setting) =>
		place.part !== 'layer' || !['hidden', 'invert_mask'].includes(place.name);
	const items = $derived(
		settings
			.filter((each) => looks.hasDial(look, each.place) || (isOffered(each) && !hasFormula(each)))
			.map((each) => ({
				...each,
				name:
					each.place.part === 'mask'
						? m.dial_picker_of_mask({ setting: each.field.label })
						: each.field.label
			}))
	);

	let picked = $state<Record<string, boolean>>({});
	const isIn = ({ id, place }: Setting) => picked[id] ?? looks.hasDial(look, place);

	function choose() {
		const chosen = items.filter(isIn);
		let next = look;
		for (const { id, place, field, layer, name } of items) {
			if (!chosen.some((each) => each.id === id)) {
				next = looks.closeDial(next, place);
				continue;
			}
			// Two of one name can't be told apart on a light.
			const isShared = chosen.some((each) => each.id !== id && each.name === name);
			const label = isShared
				? m.editor_layout_change_setting({ setting: name, layer: names.get(layer.key)! })
				: name;
			next = looks.openDial(next, place, {
				label: label === field.label ? undefined : label,
				isMain: field.kind === 'gradient'
			});
		}
		if (next !== look) onchoose(next);
	}
</script>

<ConfirmDialog
	bind:open
	title={m.dial_picker_title()}
	description={m.dial_picker_about()}
	action={m.action_done()}
	variant="default"
	confirm={async () => choose()}
	onclosed={() => {
		picked = {};
		void keepFocus();
	}}
>
	<Checklist
		legend={m.dial_picker_settings()}
		{items}
		{isIn}
		onpick={({ id }, value) => (picked[id] = value)}
		noteOn={({ layer }) => names.get(layer.key) ?? ''}
	/>
	{#if settings.some(hasFormula)}
		<p class="text-sm text-muted-foreground">{m.dial_picker_formula()}</p>
	{/if}
</ConfirmDialog>
