<!-- Which settings of an effect every light offers that runs it. The others stay as they are made. -->
<script lang="ts">
	import * as looks from '$lib/builder/look';
	import type { Look } from '$lib/builder/look';
	import Checklist from '$lib/components/checklist.svelte';
	import ConfirmDialog from '$lib/components/confirm-dialog.svelte';
	import ErrorText from '$lib/components/error-text.svelte';
	import { keepFocus } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import { labelWithLayer, MOST_DIALS, valueAt, type Setting } from './stack';

	interface Props {
		open: boolean;
		look: Look;
		/** As lights have it already. */
		saved?: Look;
		/** Of all layers, from the top down. */
		settings: readonly Setting[];
		/** Of the layers, by their keys. */
		names: ReadonlyMap<string, string>;
		onchoose: (look: Look) => void;
	}
	let { open = $bindable(), look, saved, settings, names, onchoose }: Props = $props();

	const hasFormula = ({ layer, place, field }: Setting) => {
		const value = valueAt(layer, place.part, field.key);
		return place.name === field.key && value !== undefined && looks.isFormula(value);
	};
	/**
	 * A layer's switch and the side of its mask are in the list of layers, unless the effect opens
	 * them. A cut-off does nothing without a mask.
	 */
	const isOffered = ({ layer, place, field }: Setting) =>
		place.part !== 'layer' ||
		(field.key === 'mask_cutoff' ? !!layer.mask : !['hidden', 'invert_mask'].includes(field.key));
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

	const OF_EVERY_EFFECT = ['brightness', 'flip', 'mirror'];
	let picked = $state<Record<string, boolean>>({});
	const isIn = ({ id, place }: Setting) => picked[id] ?? looks.hasDial(look, place);

	/** With what is ticked now. */
	const next = $derived.by(() => {
		if (Object.keys(picked).length === 0) return look;
		const chosen = items.filter(isIn);
		let now = items
			.filter((each) => !isIn(each))
			.reduce((l, { place }) => looks.closeDial(l, place), look);
		now = chosen.reduce((l, { place }) => looks.openDial(l, place, saved), now);
		const shown = chosen.map(({ place, name }) => looks.labelOfDial(now, place) ?? name);
		for (const { place, field, layer, name } of chosen) {
			// Two of one name can't be told apart on a light, where the effect itself has some too.
			const isShared =
				OF_EVERY_EFFECT.includes(field.key) || shown.filter((each) => each === name).length > 1;
			const label = isShared
				? labelWithLayer(field.label, names.get(layer.key)!, place.part === 'mask')
				: name;
			if (label !== field.label) now = looks.labelDial(now, place, label);
		}
		const gradients = chosen.filter(({ field }) => field.kind === 'gradient');
		return looks.chooseMainGradient(
			now,
			gradients.map(({ place }) => place),
			saved
		);
	});
	const isTooMany = $derived(next.dials.length > MOST_DIALS);
</script>

<ConfirmDialog
	bind:open
	title={m.dial_picker_title()}
	description={m.dial_picker_about()}
	action={m.action_done()}
	variant="default"
	canConfirm={!isTooMany}
	confirm={async () => {
		if (next !== look) onchoose(next);
	}}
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
	<ErrorText message={isTooMany ? m.dial_picker_too_many({ most: MOST_DIALS }) : undefined} />
	{#if settings.some(hasFormula)}
		<p class="text-sm text-muted-foreground">{m.dial_picker_formula()}</p>
	{/if}
</ConfirmDialog>
