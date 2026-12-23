<!-- The pads of a venue, to choose one of or to press. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Grid } from '$lib/api/v2/venues';
	import { backgroundOf } from './schema-form/palette';

	interface Props {
		grid: Grid;
		/** For where there are several. */
		label?: string;
		/** Counted from 0. */
		pressed: number | null | undefined;
		onpress: (pad: number) => void;
		/** The widest that a pad gets. */
		size?: string;
	}
	let { grid, label = m.shared_pads(), pressed, onpress, size = '7rem' }: Props = $props();
</script>

<div
	role="group"
	aria-label={label}
	class="grid gap-1 sm:gap-2"
	style:grid-template-columns="repeat({grid.columns}, minmax(0, {size}))"
>
	{#each grid.pads as pad, i (i)}
		<button
			type="button"
			aria-label={m.shared_pad({ number: i + 1 })}
			aria-pressed={i === pressed}
			class="aspect-square w-full rounded-md border outline-offset-2 transition-transform hover:border-ring active:scale-95 aria-pressed:outline-2 aria-pressed:outline-ring"
			style:background={backgroundOf(pad)}
			onclick={() => onpress(i)}
		></button>
	{/each}
</div>
