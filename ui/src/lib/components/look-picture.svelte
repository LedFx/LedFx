<!-- An effect with certain settings: its colours, or its picture when no setting is a colour. -->
<script lang="ts">
	import type { Settings } from '$lib/api/types';
	import { colorsOf } from '$lib/schema/look';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import EffectPicture from './effect-picture.svelte';
	import { cssGradient, cssOf, cssStripes } from './schema-form/palette';

	interface Props {
		type: string;
		config: Settings | null;
		class?: string;
	}
	let { type, config, class: className }: Props = $props();
	const ledfx = useLedFx();

	const background = $derived.by(() => {
		const { gradients, colors: saved } = ledfx.palette;
		const colors = colorsOf(ledfx.effectFields(type), config ?? {});
		if (!colors) return undefined;
		return 'gradient' in colors
			? cssGradient(cssOf(colors.gradient, gradients))
			: cssStripes(colors.colors.map((color) => cssOf(color, saved)));
	});
</script>

{#if background}
	<span aria-hidden="true" class={['block', className]} style:background></span>
{:else}
	<EffectPicture {type} class={className} />
{/if}
