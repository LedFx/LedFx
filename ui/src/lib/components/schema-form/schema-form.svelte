<!--
	A form for any schema LedFx has. It shows fields and reports changes; it doesn't know what it is
	editing. See docs/design.md, section 5.
-->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import type { Snippet } from 'svelte';
	import type { Settings } from '$lib/api/types';
	import * as Collapsible from '$lib/components/ui/collapsible';
	import { withNeeds, type Field, type FieldKind } from '$lib/schema/fields';
	import FieldRow from './field-row.svelte';
	import type { Sources } from './sources';

	interface Props {
		fields: Field[];
		values: Settings;
		errors?: Readonly<Record<string, string>>;
		sources?: Sources;
		/** The secrets that LedFx has. */
		secrets?: string[];
		/** For LedFx's own settings, whose help says more than their names. */
		helpInSight?: boolean;
		onchange: (key: string, value: unknown) => unknown;
		/** Drawn for each setting, to put something beside its usual row, or in its place. */
		wrap?: Snippet<[field: Field, row: Snippet]>;
	}
	let {
		fields,
		values,
		errors = {},
		sources = {},
		secrets = [],
		helpInSight,
		onchange,
		wrap
	}: Props = $props();

	/** What you look for first comes first: colours, then amounts, then switches. */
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
	const advancedRefused = $derived(advanced.some(({ key }) => key in errors));
	let open = $state(false);
	/** Help in sight stands nearer to its own setting than to the next. */
	const between = $derived(helpInSight ? 'gap-4' : 'gap-2');
</script>

{#snippet rows(some: Field[])}
	{#each some as field (field.key)}
		{#snippet row()}
			<FieldRow
				{field}
				{sources}
				{helpInSight}
				isStored={secrets.includes(field.key)}
				value={values[field.key] ?? field.default}
				error={errors[field.key]}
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
		<Collapsible.Root
			bind:open={() => open || advancedRefused, (value) => (open = value)}
			class="py-4 last:pb-0"
		>
			<Collapsible.Trigger
				class="flex w-full items-center gap-1.5 text-sm font-medium text-muted-foreground hover:text-foreground [&[data-state=open]_svg]:rotate-90"
			>
				<ChevronRightIcon class="size-4 transition-transform" aria-hidden="true" />
				{m.schema_form_advanced()}
			</Collapsible.Trigger>
			<Collapsible.Content class={['grid pt-3', between]}>
				{@render rows(advanced)}
			</Collapsible.Content>
		</Collapsible.Root>
	{/if}
</div>
