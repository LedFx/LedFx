<!--
	A form for any schema LedFx has. It shows fields and reports changes; it doesn't know what it is
	editing. See docs/design.md, section 5.
-->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Snippet } from 'svelte';
	import type { Settings } from '$lib/api/types';
	import Fold from '$lib/components/fold.svelte';
	import { withNeeds, type Field, type FieldKind } from '$lib/schema/fields';
	import FieldRow from './field-row.svelte';
	import type { Sources } from './sources';

	interface Props {
		fields: Field[];
		values: Settings;
		errors?: Readonly<Record<string, string>>;
		/** What they said until LedFx was back: `Draft.past`. */
		past?: Readonly<Record<string, string>>;
		sources?: Sources;
		/** The secrets that LedFx has. */
		secrets?: string[];
		/** For LedFx's own settings, whose help says more than their names. Or for some of them. */
		helpInSight?: boolean | ((field: Field) => boolean);
		onchange: (key: string, value: unknown) => unknown;
		/** Drawn for each setting, to put something beside its usual row, or in its place. */
		wrap?: Snippet<[field: Field, row: Snippet]>;
	}
	let {
		fields,
		values,
		errors = {},
		past = {},
		sources = {},
		secrets = [],
		helpInSight,
		onchange,
		wrap
	}: Props = $props();

	/** What you look for first comes first: colors, then amounts, then switches. */
	const ORDER: FieldKind[][] = [['gradient', 'color'], ['toggle']];
	function group(all: Field[]) {
		const lead = all.filter((field) => field.leads);
		const some = all.filter((field) => !field.leads);
		const [colors = [], toggles = []] = ORDER.map((kinds) =>
			some
				.filter(({ kind }) => kinds.includes(kind))
				.sort((a, b) => kinds.indexOf(a.kind) - kinds.indexOf(b.kind))
		);
		const rest = some
			.filter((field) => !colors.includes(field) && !toggles.includes(field))
			.sort((a, b) => Number(b.required) - Number(a.required));
		return [lead, colors, rest, toggles].filter((each) => each.length > 0);
	}

	const shown = $derived(withNeeds(fields, values));
	const main = $derived(group(shown.filter((field) => !field.advanced)));
	const advanced = $derived(shown.filter((field) => field.advanced));
	// A refused setting must not hide in a closed section.
	const advancedRefused = $derived(advanced.some(({ key }) => key in errors || key in past));
	let open = $state(false);
	/** Help in sight stands nearer to its own setting than to the next. */
	const between = $derived(helpInSight === true ? 'gap-4' : 'gap-2');
</script>

{#snippet rows(some: Field[])}
	{#each some as field (field.key)}
		{#snippet row()}
			<FieldRow
				{field}
				{sources}
				helpInSight={typeof helpInSight === 'function' ? helpInSight(field) : helpInSight}
				isStored={secrets.includes(field.key)}
				value={values[field.key] ?? field.default}
				error={errors[field.key]}
				past={past[field.key]}
				onchange={(value) => onchange(field.key, value)}
			/>
		{/snippet}
		{#if wrap}{@render wrap(field, row)}{:else}{@render row()}{/if}
	{/each}
{/snippet}

<div class="divide-y">
	{#each main as some, i (i)}
		<div class={['grid py-4 first:pt-0 last:pb-0', between]}>{@render rows(some)}</div>
	{/each}
	{#if advanced.length > 0}
		<Fold
			title={m.schema_form_advanced()}
			bind:open={() => open || advancedRefused, (value) => (open = value)}
			class="py-4 last:pb-0"
			contentClass={['grid pt-3', between]}
		>
			{@render rows(advanced)}
		</Fold>
	{/if}
</div>
