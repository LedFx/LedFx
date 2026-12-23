<!-- Everything about one layer: its own settings, and how it mixes with what is below. -->
<script lang="ts">
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import { untrack } from 'svelte';
	import type { Layer, Param, Place } from '$lib/builder/look';
	import type { Reason } from '$lib/builder/wire';
	import OptionControl from '$lib/components/schema-form/option-control.svelte';
	import * as Collapsible from '$lib/components/ui/collapsible';
	import { Label } from '$lib/components/ui/label';
	import { Switch } from '$lib/components/ui/switch';
	import { m } from '$lib/paraglide/messages.js';
	import { parseFields, type Field } from '$lib/schema/fields';
	import LayerForm, { type Shared } from './layer-form.svelte';
	import { mixOf } from './stack';
	import type { NodeType } from './types';

	type Part = Place['part'];
	interface Props extends Shared {
		layer: Layer;
		type?: NodeType;
		/** The node that lays a layer on the ones below: its settings are mode and opacity. */
		mixing: NodeType;
		/** What can be a mask. */
		masks: readonly NodeType[];
		/** Those of this layer. */
		problems?: readonly Reason[];
		/** Starts with the mixing closed, where there is little room. */
		compact?: boolean;
		onset: (part: Part, field: Field, value: Param) => void;
		onstop: (part: Part, field: Field) => void;
		/** A type of mask, or none. */
		onmask: (type: string | undefined) => void;
		oninvert: (invert: boolean) => void;
	}
	let {
		layer,
		type,
		mixing,
		masks,
		problems = [],
		compact = false,
		onset,
		onstop,
		onmask,
		oninvert,
		...shared
	}: Props = $props();
	const uid = $props.id();

	const mask = $derived(masks.find(({ id }) => id === layer.mask?.type));
	const fields = $derived(type ? parseFields(type.schema) : []);
	const mixFields = $derived(parseFields(mixing.schema, { hidden: ['hidden', 'invert_mask'] }));
	const maskFields = $derived(mask ? parseFields(mask.schema) : []);
	const mixValues = $derived(mixOf(layer));

	const errorsOf = (part: Part) =>
		Object.fromEntries(
			problems.flatMap(({ message, place }) =>
				place?.part === part && place.name
					? [[place.name, { message, position: place.position }]]
					: []
			)
		);
	const loose = $derived(problems.filter(({ place }) => !place?.name));
	const mixRefused = $derived(problems.some(({ place }) => place && place.part !== 'params'));
	const invertError = $derived(errorsOf('layer').invertMask?.message);
	let open = $state(untrack(() => !compact));
</script>

<div class="grid gap-4">
	{#each loose as problem, i (i)}
		<p role="alert" class="text-sm font-medium text-destructive">{problem.message}</p>
	{/each}
	{#if type}
		<LayerForm
			{...shared}
			{fields}
			values={layer.params}
			errors={errorsOf('params')}
			onchange={(field, value) => onset('params', field, value)}
			onstop={(field) => onstop('params', field)}
		/>
	{:else}
		<p class="text-sm text-muted-foreground">
			{m.layer_settings_unknown()}
		</p>
	{/if}

	<Collapsible.Root
		bind:open={() => open || mixRefused, (value) => (open = value)}
		class="border-t pt-2"
	>
		<Collapsible.Trigger
			class="flex min-h-10 w-full items-center gap-1.5 text-sm font-semibold [&[data-state=open]_svg]:rotate-90"
		>
			<ChevronRightIcon class="size-4 transition-transform" aria-hidden="true" />
			{m.layer_settings_mixing()}
		</Collapsible.Trigger>
		<Collapsible.Content class="grid gap-4 pt-2">
			<LayerForm
				{...shared}
				fields={mixFields}
				values={mixValues}
				errors={errorsOf('layer')}
				onchange={(field, value) => onset('layer', field, value)}
				onstop={(field) => onstop('layer', field)}
			/>
			<div class="grid gap-1.5">
				<label for="{uid}-mask" class="text-sm">{m.layer_settings_mask()}</label>
				<OptionControl
					id="{uid}-mask"
					options={masks.map(({ id, name }) => ({ value: id, label: name }))}
					value={layer.mask?.type ?? ''}
					empty=""
					onchange={(value) => onmask((value as string) || undefined)}
				/>
			</div>
			{#if layer.mask}
				<div class="flex min-h-10 items-center justify-between gap-3">
					<Label for="{uid}-invert" class="font-normal">{m.layer_settings_invert()}</Label>
					<Switch
						id="{uid}-invert"
						aria-describedby={invertError ? `${uid}-invert-error` : undefined}
						bind:checked={() => mixValues.invert_mask, oninvert}
					/>
				</div>
				{#if invertError}
					<p id="{uid}-invert-error" role="alert" class="text-xs font-medium text-destructive">
						{invertError}
					</p>
				{/if}
			{/if}
			{#if mask}
				<div class="border-l pl-3">
					<LayerForm
						{...shared}
						fields={maskFields}
						values={layer.mask!.params}
						errors={errorsOf('mask')}
						onchange={(field, value) => onset('mask', field, value)}
						onstop={(field) => onstop('mask', field)}
					/>
				</div>
			{/if}
		</Collapsible.Content>
	</Collapsible.Root>
</div>
