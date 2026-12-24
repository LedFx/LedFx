<script lang="ts">
	import type { HTMLInputAttributes } from 'svelte/elements';
	import { Input } from '$lib/components/ui/input';
	import { cn } from '$lib/utils';

	type Props = Omit<HTMLInputAttributes, 'value' | 'onchange' | 'type' | 'files' | 'step'> & {
		value: unknown;
		step?: number;
		nullable?: boolean;
		/**
		 * What is typed beyond its limits becomes the limit, and with a step of 1 it is whole. A form
		 * that says why it can't save leaves this off.
		 */
		keeps?: boolean;
		onchange: (value: number | null) => void;
	};
	let {
		value,
		step,
		nullable = false,
		keeps = false,
		onchange,
		class: className,
		...rest
	}: Props = $props();

	// 0.30000000000000004 is not what anyone set.
	const shown = $derived(typeof value === 'number' ? String(+value.toPrecision(6)) : '');

	function kept(number: number) {
		if (!keeps) return number;
		const whole = step === 1 ? Math.round(number) : number;
		return Math.min(Number(rest.max ?? Infinity), Math.max(Number(rest.min ?? -Infinity), whole));
	}

	function commit(input: HTMLInputElement) {
		const number = kept(input.valueAsNumber);
		if (Number.isFinite(number)) {
			if (number !== value) onchange(number);
			input.value = shown; // what became of it
		} else if (nullable && input.value === '') onchange(null);
		else input.value = shown;
	}
</script>

<Input
	{...rest}
	type="number"
	step={step ?? 'any'}
	value={shown}
	class={cn(
		'h-8 [appearance:textfield] text-right tabular-nums [&::-webkit-inner-spin-button]:appearance-none',
		className
	)}
	onchange={(event) => commit(event.currentTarget)}
/>
