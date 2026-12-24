<!-- How strong the colours are that LedFx takes from a picture. -->
<script lang="ts">
	import type { CoverStyle } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { PICTURE_STYLES } from '$lib/picture-styles';
	import Choice from './choice.svelte';
	import { cssGradient } from './schema-form/palette';

	interface Props {
		gradients: Partial<Record<CoverStyle, string | null>>;
		chosen: CoverStyle | undefined;
		onchoose: (style: CoverStyle) => void;
	}
	let { gradients, chosen, onchoose }: Props = $props();
</script>

<Choice
	legend={m.cover_style_legend()}
	options={PICTURE_STYLES.map(({ key, label }) => ({ value: key, label: label() }))}
	isChosen={(style) => style === chosen}
	{onchoose}
	class="grid-cols-3"
>
	{#snippet picture(style)}
		<span class="h-5 rounded-sm bg-muted" style:background={cssGradient(gradients[style] ?? '')}
		></span>
	{/snippet}
</Choice>
