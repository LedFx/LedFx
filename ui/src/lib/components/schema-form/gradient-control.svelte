<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import CheckIcon from '@lucide/svelte/icons/check';
	import PencilIcon from '@lucide/svelte/icons/pencil';
	import type { Swatch } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import * as Popover from '$lib/components/ui/popover';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import AllColoursLink from './all-colours-link.svelte';
	import type { ControlProps } from './control-props';
	import GradientEditor from './gradient-editor.svelte';
	import OwnSwatch from './own-swatch.svelte';
	import { cssGradient, cssOf, swatchOf } from './palette';

	interface Props extends ControlProps {
		labelledby: string;
	}
	let { id, labelledby, value, disabled, onchange, ...rest }: Props = $props();
	const ledfx = useLedFx();

	let open = $state(false);
	let editing = $state(false);
	const gradients = $derived(ledfx.palette.gradients);
	const css = $derived(cssOf(value, gradients));
	const chosen = $derived(swatchOf(value, gradients));
	const name = $derived(chosen?.name ?? m.gradient_control_custom());

	let from = $state.raw<Swatch>();
	const mix = (css: string) => {
		if (chosen?.id === value) from = chosen?.builtin ? undefined : chosen;
		void onchange(css);
	};
	const choose = (swatch: Swatch) => {
		from = undefined;
		void onchange(swatch.id);
		open = false;
	};
</script>

<Popover.Root bind:open onOpenChangeComplete={(isOpen) => !isOpen && (editing = false)}>
	<Popover.Trigger
		{id}
		{disabled}
		{...rest}
		aria-labelledby="{labelledby} {id}-name"
		class="grid gap-2 rounded-md border p-2 text-left text-sm hover:border-ring"
	>
		<span
			class="h-5 rounded-sm inset-ring inset-ring-foreground/15"
			style:background={cssGradient(css)}
		></span>
		<span id="{id}-name">{name}</span>
	</Popover.Trigger>
	<Popover.Content align="end" class="max-h-96 w-80 gap-1 overflow-y-auto p-2">
		{#if editing}
			<div class="grid gap-3 p-1">
				<GradientEditor {css} onchange={mix} />
				<OwnSwatch kind="gradients" {value} {css} {from} {onchange} />
			</div>
		{:else}
			<Button variant="ghost" class="justify-start" onclick={() => (editing = true)}>
				<PencilIcon />{m.gradient_control_edit({ name })}
			</Button>
			{#each gradients as each (each.id)}
				<button
					type="button"
					aria-pressed={each.id === chosen?.id}
					class="grid grid-cols-[1fr_7rem_1rem] items-center gap-3 rounded-md p-2 text-left text-sm hover:bg-accent aria-pressed:bg-accent"
					onclick={() => choose(each)}
				>
					<span
						class="h-5 rounded-sm inset-ring inset-ring-foreground/15"
						style:background={cssGradient(each.css)}
					></span>
					<span class="truncate">{each.name}</span>
					{#if each.id === chosen?.id}
						<CheckIcon class="size-4 text-primary-strong" aria-hidden="true" />
					{/if}
				</button>
			{/each}
			<AllColoursLink />
		{/if}
	</Popover.Content>
</Popover.Root>
