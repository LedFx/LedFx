<script lang="ts">
	import type { HTMLInputAttributes } from 'svelte/elements';
	import { Input } from '$lib/components/ui/input';
	import { fromShown, toShown, withUnit } from '$lib/schema/percent';
	import { cn } from '$lib/utils';

	type Props = Omit<
		HTMLInputAttributes,
		'value' | 'onchange' | 'type' | 'files' | 'min' | 'max' | 'step'
	> & {
		value: unknown;
		min?: number;
		max?: number;
		step?: number;
		/** Shown and typed as a percentage of this. The value and its limits are not in percent. */
		percentOf?: number;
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
		min,
		max,
		step,
		percentOf,
		nullable = false,
		keeps = false,
		onchange,
		class: className,
		...rest
	}: Props = $props();

	// 0.30000000000000004 is not what anyone set.
	const shown = $derived(
		typeof value === 'number' ? String(+toShown(value, percentOf).toPrecision(6)) : ''
	);

	const inShown = (limit?: number) => (limit === undefined ? undefined : toShown(limit, percentOf));

	function kept(number: number) {
		if (!keeps) return number;
		const whole = step === 1 ? Math.round(number) : number;
		return Math.min(max ?? Infinity, Math.max(min ?? -Infinity, whole));
	}

	function commit(input: HTMLInputElement) {
		const number = kept(fromShown(input.valueAsNumber, percentOf));
		if (Number.isFinite(number)) {
			if (number !== value) onchange(number);
			input.value = shown; // what became of it
		} else if (nullable && input.value === '') onchange(null);
		else input.value = shown;
	}
</script>

{#snippet box(unitClass?: string)}
	<Input
		{...rest}
		type="number"
		min={inShown(min)}
		max={inShown(max)}
		step={inShown(step) ?? 'any'}
		value={shown}
		aria-valuetext={unitClass && shown ? withUnit(shown, percentOf) : undefined}
		class={cn(
			'h-8 [appearance:textfield] text-right tabular-nums [&::-webkit-inner-spin-button]:appearance-none',
			unitClass,
			className
		)}
		onchange={(event) => commit(event.currentTarget)}
	/>
{/snippet}

{#if percentOf === undefined}
	{@render box()}
{:else}
	<span class="relative shrink-0">
		{@render box('pr-6')}
		<span
			aria-hidden="true"
			class="pointer-events-none absolute inset-y-0 right-2 flex items-center text-sm text-muted-foreground"
		>
			%
		</span>
	</span>
{/if}
