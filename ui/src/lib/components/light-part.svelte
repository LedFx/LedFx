<!--
	One part of a light: pixels of a device, or a gap. People count pixels from 1, LedFx from 0.
-->
<script lang="ts">
	import { GAP, type Segment } from '$lib/api/types';
	import { Label } from '$lib/components/ui/label';
	import { Slider } from '$lib/components/ui/slider';
	import { Switch } from '$lib/components/ui/switch';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';
	import ErrorText from './error-text.svelte';
	import RowActions from './row-actions.svelte';
	import NumberInput from './schema-form/number-input.svelte';
	import OptionControl from './schema-form/option-control.svelte';

	interface Props {
		name: string;
		part: Segment;
		error?: string;
		isFirst: boolean;
		isLast: boolean;
		onchange: (changes: Partial<Segment>) => void;
		onmove: (by: -1 | 1) => void;
		onremove: () => void;
	}
	let { name, part, error, isFirst, isLast, onchange, onmove, onremove }: Props = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	const choices = $derived([
		...ledfx.devices.toSorted(byName).map(({ id, name }) => ({ value: id, label: name })),
		{ value: GAP, label: m.light_part_gap() }
	]);
	const isGap = $derived(part.device_id === GAP);
	const isMissing = $derived(ledfx.isMissing(part));
	const first = $derived(part.start + 1);
	const last = $derived(part.end + 1);
	const pixels = $derived(ledfx.pixelsOf(part.device_id));

	function setRange(a: number, b: number) {
		const within = (pixel: number) =>
			Math.min(pixels ?? Infinity, Math.max(1, Math.round(pixel))) - 1;
		onchange({ start: within(Math.min(a, b)), end: within(Math.max(a, b)) });
	}
</script>

<!-- words: what stands above it, if nothing else says what it is. -->
{#snippet pixel(label: string, value: number, set: (value: number) => void, words?: string)}
	<div class="grid shrink-0 gap-1">
		{#if words}
			<span class="text-xs text-muted-foreground" aria-hidden="true">{words}</span>
		{/if}
		<NumberInput
			aria-label={label}
			{value}
			min={1}
			max={pixels}
			step={1}
			class="w-20"
			onchange={(entered) => set(entered ?? value)}
		/>
	</div>
{/snippet}

<div class="grid grid-cols-1 gap-3">
	<div class="flex items-center gap-1">
		<div class="min-w-0 flex-1">
			<OptionControl
				id={uid}
				aria-label={m.light_part_device({ name })}
				options={choices}
				value={part.device_id}
				onchange={(value) => onchange(ledfx.wholeOf(value as Segment['device_id']))}
			/>
		</div>
		<RowActions
			upLabel={m.light_part_row_up({ name })}
			downLabel={m.light_part_row_down({ name })}
			removeLabel={m.action_remove_name({ name })}
			{isFirst}
			{isLast}
			{onmove}
			{onremove}
		/>
	</div>
	{#if isMissing}
		<p class="text-sm text-muted-foreground">
			{m.light_part_missing({ count: last - first + 1 })}
		</p>
	{:else if isGap}
		<div class="flex items-center justify-between gap-3 text-sm">
			{m.light_part_skip()}
			{@render pixel(m.light_part_skip_label({ name }), last - first + 1, (length) =>
				setRange(1, length)
			)}
		</div>
	{:else}
		<div class="flex items-end gap-3">
			{@render pixel(
				m.light_part_first({ name }),
				first,
				(value) => setRange(value, last),
				m.shared_first_led()
			)}
			<Slider
				type="multiple"
				min={1}
				max={Math.max(pixels ?? 0, last)}
				step={1}
				thumbLabel={[m.light_part_first({ name }), m.light_part_last({ name })]}
				bind:value={
					() => [first, last],
					([a = first, b = last]) => {
						if (a !== first || b !== last) setRange(a, b);
					}
				}
			/>
			{@render pixel(
				m.light_part_last({ name }),
				last,
				(value) => setRange(first, value),
				m.light_part_last_led()
			)}
		</div>
		<Label class="justify-between font-normal">
			{m.light_part_backwards()}
			<Switch bind:checked={() => part.invert ?? false, (invert) => onchange({ invert })} />
		</Label>
	{/if}
	<ErrorText message={error} />
</div>
