<!--
	A light in its own order, cut into parts: a bar from its first LED to its last, or a matrix from its
	top row down. The borders are the thumbs of a slider, for a pointer, a finger and the keys.
-->
<script lang="ts">
	import { GAP, type Virtual } from '$lib/api/types';
	import { Slider } from '$lib/components/ui/slider';
	import { lengthOf } from '$lib/layout/layout';
	import type { Plan } from '$lib/layout/split';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	interface Props {
		light: Virtual;
		plan: Plan;
		lengths: number[];
		borders: number[];
		onmove: (at: number, to: number) => void;
	}
	let { light, plan, lengths, borders, onmove }: Props = $props();
	const ledfx = useLedFx();

	const isMatrix = $derived(plan.unit === 'row');
	// A vertical slider counts from the bottom, and the rows from the top.
	const flipped = (values: number[]) =>
		isMatrix ? values.map((value) => plan.units - value).reverse() : values;
	const thumbs = $derived(flipped(borders));

	function move(values: number[]) {
		const at = values.findIndex((value, i) => value !== thumbs[i]);
		if (at < 0) return;
		const value = values[at]!;
		if (isMatrix) onmove(borders.length - 1 - at, plan.units - value);
		else onmove(at, value);
	}
	const labels = $derived.by(() => {
		const inOrder = borders.map((_, i) => m.split_picture_border({ first: i + 1, second: i + 2 }));
		return isMatrix ? inOrder.reverse() : inOrder;
	});
	const pieces = $derived(
		light.segments.map((segment) => ({
			length: lengthOf(segment),
			name: segment.device_id === GAP ? '' : (ledfx.device(segment.device_id)?.name ?? '')
		}))
	);
</script>

{#snippet slider()}
	<Slider
		type="multiple"
		orientation={isMatrix ? 'vertical' : 'horizontal'}
		min={0}
		max={plan.units}
		step={1}
		autoSort={false}
		thumbPositioning="exact"
		thumbLabel={labels}
		class="**:data-[slot=slider-range]:bg-transparent {isMatrix ? '' : 'py-2'}"
		bind:value={() => thumbs, move}
	/>
{/snippet}

{#snippet bar(direction: string)}
	<div
		class="flex {direction} size-full overflow-hidden rounded-md bg-stage text-stage-foreground"
		aria-hidden="true"
	>
		{#each lengths as length, i (i)}
			<div
				class={[
					'flex min-h-0 min-w-0 items-center justify-center overflow-hidden text-xs tabular-nums',
					i % 2 ? 'bg-stage-foreground/10' : 'bg-stage-foreground/30'
				]}
				style:flex="{length} 1 0"
			>
				<span class="rounded bg-stage px-1.5">{i + 1}</span>
			</div>
		{/each}
	</div>
{/snippet}

{#if isMatrix}
	<div class="flex gap-3 px-2" style:height="{Math.min(16, Math.max(9, plan.units))}rem">
		{@render slider()}
		<div class="min-w-0 flex-1">{@render bar('flex-col')}</div>
	</div>
{:else}
	<div class="px-1.5">
		<div class="h-9">{@render bar('flex-row')}</div>
		{@render slider()}
		{#if pieces.length > 1}
			<div class="flex gap-px text-xs text-muted-foreground" aria-label={m.split_picture_devices()}>
				{#each pieces as { length, name }, i (i)}
					<span class={['truncate', name && 'border-t-2 pt-0.5']} style:flex="{length} 1 0">
						{name}
					</span>
				{/each}
			</div>
		{/if}
	</div>
{/if}
