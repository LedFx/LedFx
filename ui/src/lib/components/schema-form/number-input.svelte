<script lang="ts">
	import type { HTMLInputAttributes } from 'svelte/elements';
	import { Input } from '$lib/components/ui/input';
	import { cn } from '$lib/utils';

	type Props = Omit<HTMLInputAttributes, 'value' | 'onchange' | 'type' | 'files' | 'step'> & {
		value: unknown;
		step?: number;
		nullable?: boolean;
		onchange: (value: number | null) => void;
	};
	let { value, step, nullable = false, onchange, class: className, ...rest }: Props = $props();

	// 0.30000000000000004 is not what anyone set.
	const shown = $derived(typeof value === 'number' ? String(+value.toPrecision(6)) : '');

	function commit(input: HTMLInputElement) {
		const number = input.valueAsNumber;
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
