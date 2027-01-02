<!-- The presets of an effect, to choose one. -->
<script lang="ts">
	import type { Preset } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { colorsOf } from '$lib/schema/look';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import LookPicture from './look-picture.svelte';
	import PictureTile from './picture-tile.svelte';

	interface Props {
		/** The type of the effect. */
		type: string;
		presets: readonly Preset[];
		current?: Preset;
		/** It is on its way. */
		starting?: Preset;
		onchoose: (preset: Preset) => void;
	}
	let { type, presets, current, starting, onchoose }: Props = $props();
	const ledfx = useLedFx();

	/** Two rows. The settings below must stay in sight. */
	const FEW = 6;
	let all = $state(false);
	const shown = $derived(all ? presets : presets.slice(0, FEW));
	const fields = $derived(ledfx.effectFields(type));
	// Without colors every preset would have the same picture.
	const pictured = $derived(presets.some(({ effect }) => colorsOf(fields, effect.config)));
</script>

<div class="grid grid-cols-3 gap-2">
	{#each shown as preset (preset.id)}
		<PictureTile
			small
			name={preset.name}
			current={preset === current}
			starting={preset === starting}
			onclick={() => onchoose(preset)}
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
