<!-- One of several things, and below it the settings that the chosen one has. -->
<script lang="ts">
	import type { Settings } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import type { Field } from '$lib/schema/fields';
	import type { ControlProps } from './control-props';
	import FieldRow from './field-row.svelte';
	import OptionControl from './option-control.svelte';
	import type { Option, Sources } from './sources';

	interface Props extends ControlProps {
		field: Extract<Field, { kind: 'variant' }>;
		options: Option[];
		sources: Sources;
		helpInSight: boolean;
	}
	let { field, options, value, sources, helpInSight, onchange, ...control }: Props = $props();

	const stored = $derived((value ?? {}) as Settings);
	/**
	 * Chosen, but LedFx can't have it yet: something that it needs has no value. It ends when LedFx
	 * gets another one from elsewhere.
	 */
	let begun = $state.raw<{ next: Settings; instead: string }>();
	const instead = $derived(JSON.stringify(stored));
	const unsent = $derived(begun?.instead === instead ? begun.next : undefined);
	const now = $derived(unsent ?? stored);
	const parts = $derived(field.parts[String(now[field.by])] ?? []);

	function set(next: Settings) {
		const isWhole = (field.parts[String(next[field.by])] ?? []).every(
			({ key, required }) => !required || (next[key] ?? '') !== ''
		);
		begun = isWhole ? undefined : { next, instead };
		if (isWhole) onchange(next);
	}
	function choose(option: unknown) {
		// Back to what LedFx has, with its settings.
		if (option === stored[field.by]) begun = undefined;
		else set({ [field.by]: option });
	}
</script>

<OptionControl {...control} {options} value={now[field.by]} onchange={choose} />
{#each parts as part (part.key)}
	<FieldRow
		field={part}
		{sources}
		{helpInSight}
		value={now[part.key] ?? part.default}
		onchange={(entered) => set({ ...now, [part.key]: entered })}
	/>
{/each}
{#if unsent}
	<p class="text-sm text-muted-foreground" role="status">{m.variant_control_unsent()}</p>
{/if}
