<!--
	The schema's form for one part of a layer. A setting that may vary can follow a signal, or be
	worked out by a formula, instead of being a value.
-->
<script lang="ts">
	import { tick, type Snippet } from 'svelte';
	import { isFollow, isFormula, type Follow, type Param } from '$lib/builder/look';
	import type { Signal } from '$lib/builder/signals';
	import SchemaForm from '$lib/components/schema-form/schema-form.svelte';
	import type { Sources } from '$lib/components/schema-form/sources';
	import { Button } from '$lib/components/ui/button';
	import type { Field } from '$lib/schema/fields';
	import { m } from '$lib/paraglide/messages.js';
	import FollowControl from './follow-control.svelte';
	import FormulaField from './formula-field.svelte';
	import { tidy } from './stack';
	import type { FormulaProblem, OnHeard } from './types';

	export interface Shared {
		signals: readonly Signal[];
		onheard: OnHeard;
		sources?: Sources;
	}
	interface Props extends Shared {
		fields: Field[];
		values: Readonly<Record<string, Param>>;
		errors?: Readonly<Record<string, FormulaProblem>>;
		onchange: (field: Field, value: Param) => void;
		/** Back from a follow or a formula to a value. */
		onstop: (field: Field) => void;
		/** Whether a formula is offered. A dial can't open one. */
		formulas?: boolean;
	}
	let {
		fields,
		values,
		errors = {},
		signals,
		onheard,
		sources,
		onchange,
		onstop,
		formulas = true
	}: Props = $props();

	const messages = $derived(
		Object.fromEntries(Object.entries(errors).map(([name, { message }]) => [name, message]))
	);

	function formulaFrom(value: Param): string {
		if (!isFollow(value as Follow)) return String(value);
		const { follow, from, to } = value as Follow;
		return `${tidy(from)} + ${tidy(to - from)} * ${follow}`;
	}
	const namesFor = (field: Field) => [
		...signals,
		...(field.varies === 'pixel'
			? [
					{ id: 'x', name: m.layer_form_x() },
					{ id: 'y', name: m.layer_form_y() }
				]
			: []),
		{ id: 't', name: m.layer_form_t() }
	];
	let root = $state<HTMLElement>();
	/** A follow and a formula take each other's place, and the focus goes along. */
	async function focus(key: string, selector: string) {
		await tick();
		root?.querySelector<HTMLElement>(`[data-field="${CSS.escape(key)}"] ${selector}`)?.focus();
	}
	function toFormula(field: Field, value: Param) {
		onchange(field, { formula: formulaFrom(value) });
		void focus(field.key, 'input');
	}
	function toPlain(field: Field) {
		onstop(field);
		void focus(field.key, '[data-opens]');
	}
	const set = (key: string, value: unknown) =>
		onchange(
			fields.find((field) => field.key === key)!,
			value as Param
		);
</script>

<div bind:this={root} class="contents">
	<SchemaForm {fields} {values} errors={messages} {sources} onchange={set}>
		{#snippet wrap(field, row)}
			{#if !field.varies || (field.kind !== 'slider' && field.kind !== 'number')}
				{@render row()}
			{:else}
				{@render varying(field, row, values[field.key] ?? (field.default as Param | undefined))}
			{/if}
		{/snippet}
	</SchemaForm>
</div>

{#snippet varying(
	field: Field & { kind: 'slider' | 'number' },
	row: Snippet,
	value: Param | undefined
)}
	{#if value !== undefined && isFormula(value)}
		<div class="grid gap-1.5" data-field={field.key}>
			<div class="flex flex-wrap items-center justify-between gap-2">
				<span class="text-sm">{field.label}</span>
				<Button variant="ghost" class="h-10 md:h-8" onclick={() => toPlain(field)}>
					{m.layer_form_plain()}
				</Button>
			</div>
			<FormulaField
				label={field.label}
				value={value.formula}
				names={namesFor(field)}
				percentOf={field.percentOf}
				refused={errors[field.key]}
				onchange={(formula) => onchange(field, { formula })}
			/>
		</div>
	{:else}
		<div class="flex flex-wrap items-start gap-x-1" data-field={field.key}>
			{#if !isFollow(value as Follow)}
				<div class="min-w-48 flex-1">{@render row()}</div>
			{/if}
			<FollowControl
				label={field.label}
				value={(value ?? (field.kind === 'slider' ? field.min : 0)) as number | Follow}
				min={field.min ?? 0}
				max={field.max ?? 1}
				step={field.kind === 'slider' ? field.step : 0.01}
				percentOf={field.percentOf}
				{signals}
				{onheard}
				error={isFollow(value as Follow) ? messages[field.key] : undefined}
				onfollow={(follow) => onchange(field, follow)}
				onstop={() => onstop(field)}
				onformula={formulas ? () => toFormula(field, value as Param) : undefined}
			/>
		</div>
	{/if}
{/snippet}
