<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import * as Popover from '$lib/components/ui/popover';
	import { hexOf } from '$lib/schema/gradient';
	import type { Swatch } from '$lib/api/types';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import AllColoursLink from './all-colours-link.svelte';
	import ColorInput from './color-input.svelte';
	import type { ControlProps } from './control-props';
	import OwnSwatch from './own-swatch.svelte';
	import { cssOf, swatchOf } from './palette';

	interface Props extends ControlProps {
		label: string;
	}
	let { id, label, value, disabled, onchange, ...rest }: Props = $props();
	const ledfx = useLedFx();

	const colors = $derived(ledfx.palette.colors);
	const chosen = $derived(swatchOf(value, colors));
	const color = $derived(cssOf(value, colors));
	// The browser's picker takes #rrggbb only.
	const hex = $derived(hexOf(color) ?? '#000000');

	let from = $state.raw<Swatch>();
	const mix = (css: string) => {
		if (chosen?.id === value) from = chosen?.builtin ? undefined : chosen;
		void onchange(css);
	};
	const choose = (swatch: Swatch) => {
		from = undefined;
		void onchange(swatch.id);
	};
</script>

<Popover.Root>
	<Popover.Trigger
		{id}
		{disabled}
		{...rest}
		class="flex h-8 items-center gap-2 rounded-md border px-2 text-sm tabular-nums hover:border-ring"
	>
		<span class="size-4 rounded-sm border" style:background-color={hex}></span>
		{hex}
	</Popover.Trigger>
	<Popover.Content align="end" class="w-64">
		<ColorInput label={m.color_control_any()} value={hex} onchange={mix} />
		<div
			class="grid grid-cols-8 gap-1.5"
			role="group"
			aria-label={m.color_control_saved({ label })}
		>
			{#each colors as swatch (swatch.id)}
				<button
					type="button"
					title={swatch.label}
					aria-label={swatch.label}
					aria-pressed={swatch.id === chosen?.id}
					class="aspect-square rounded-sm border aria-pressed:ring-2 aria-pressed:ring-ring aria-pressed:ring-offset-1"
					style:background-color={swatch.css}
					onclick={() => choose(swatch)}
				></button>
			{/each}
		</div>
		<OwnSwatch kind="colors" {value} css={hex} {from} {onchange} />
		<AllColoursLink />
	</Popover.Content>
</Popover.Root>
