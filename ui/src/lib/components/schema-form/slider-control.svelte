<script lang="ts">
	import { Slider } from '$lib/components/ui/slider';
	import { decimalsOf } from '$lib/schema/fields';
	import { toShown, withUnit } from '$lib/schema/percent';

	interface Props {
		label: string;
		value: number;
		min: number;
		max: number;
		step: number;
		/** Read as a percentage of this. The value and its limits are not in percent. */
		percentOf?: number;
		disabled: boolean;
		onchange: (value: number) => void;
	}
	let { label, value, min, max, step, percentOf, disabled, onchange }: Props = $props();

	const within = (number: number) => Math.min(max, Math.max(min, number));
	const tidy = (number: number) => Number(number.toFixed(decimalsOf(step)));
	// With limits such as 0.1 to 64 in steps of 1, it would offer 1.1, 2.1 and never 64.
	const lowest = $derived(tidy(Math.floor(min / step) * step));
	const highest = $derived(tidy(Math.ceil(max / step) * step));

	const stepOf = (number: number) => Math.round(number / step);
	// The slider only knows its steps. Given a value between two of them, or beyond the limits, it
	// corrects it and calls that a change, which would overwrite a setting just by showing it. So it
	// gets the nearest step, and only another step is a change.
	const shown = $derived(tidy(stepOf(within(value)) * step));

	function change(next: number) {
		if (stepOf(next) !== stepOf(shown)) onchange(within(tidy(next)));
	}
</script>

<Slider
	type="single"
	bind:value={() => shown, change}
	min={lowest}
	max={highest}
	{step}
	{disabled}
	thumbLabel={label}
	thumbText={percentOf === undefined
		? undefined
		: withUnit(String(toShown(value, percentOf)), percentOf)}
	class="py-2"
/>
