<!-- One setting: its label and help, the control for its kind, a way back to its default, and its error. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import RotateCcwIcon from '@lucide/svelte/icons/rotate-ccw';
	import { Button } from '$lib/components/ui/button';
	import { Input } from '$lib/components/ui/input';
	import { Switch } from '$lib/components/ui/switch';
	import type { Field } from '$lib/schema/fields';
	import { outsideLimits } from '$lib/schema/limits';
	import ErrorText from '../error-text.svelte';
	import ColorControl from './color-control.svelte';
	import HelpTip from './help-tip.svelte';
	import GradientControl from './gradient-control.svelte';
	import NumberInput from './number-input.svelte';
	import OptionControl from './option-control.svelte';
	import SliderControl from './slider-control.svelte';
	import PictureControl from './picture-control.svelte';
	import SecretControl from './secret-control.svelte';
	import type { Sources } from './sources';
	import VariantControl from './variant-control.svelte';

	interface Props {
		field: Field;
		value: unknown;
		error?: string;
		/** What it said until LedFx was back. */
		past?: string;
		sources: Sources;
		/** For a secret: LedFx has one. For text: it holds one that LedFx doesn't show. */
		isStored?: boolean;
		/** The help stays in sight, not behind a button. */
		helpInSight?: boolean;
		onchange: (value: unknown) => unknown;
	}
	let {
		field,
		value,
		error: refused,
		past,
		sources,
		isStored = false,
		helpInSight = false,
		onchange
	}: Props = $props();

	const uid = $props.id();

	/** Why the number that was set last is outside its limits. LedFx says that too, but not in percent. */
	let outside = $state<string>();
	const error = $derived(refused && (outside ?? refused));
	function setNumber(next: number | null) {
		outside =
			field.kind === 'number' || field.kind === 'slider' ? outsideLimits(next, field) : undefined;
		onchange(next);
	}
	const control = $derived({
		id: uid,
		disabled: field.readOnly,
		'aria-invalid': error ? true : undefined,
		'aria-describedby':
			[field.help && `${uid}-help`, error && `${uid}-error`].filter(Boolean).join(' ') || undefined
	} as const);
	/** What "None" sends, where there is one. */
	const empty = $derived(
		field.nullable ? null : field.kind === 'reference' && !field.required ? '' : undefined
	);
	const canReset = $derived(
		!field.readOnly &&
			field.default !== undefined &&
			!sameValue(value, field.default) &&
			// "None" is in its list.
			!(field.kind === 'reference' && field.default === empty)
	);
	const options = $derived.by(() => {
		if (field.kind === 'reference') return sources[field.source];
		if (field.kind !== 'choice' && field.kind !== 'variant') return undefined;
		const { labels, optionHelp } = field;
		const own = field.kind === 'choice' && field.takesOthers && typeof value === 'string';
		const all = new Set([...field.options, ...(own ? [value] : [])]);
		return [...all].map((option) => ({
			value: option,
			label: labels[option] ?? String(option),
			help: optionHelp[option]
		}));
	});
	const suggestions = $derived((field.kind === 'text' && field.suggestions) || []);
	const text = $derived(value === null || value === undefined ? '' : [value].flat().join(', '));

	/** LedFx may write a color as #FF0000 in a schema and #ff0000 in a config. */
	function sameValue(a: unknown, b: unknown) {
		return typeof a === 'string' && typeof b === 'string' && field.kind === 'color'
			? a.toLowerCase() === b.toLowerCase()
			: a === b || (Array.isArray(a) && String(a) === String(b));
	}
	function commitText(entered: string) {
		if (entered === text) return;
		if (field.kind === 'numbers') onchange(numbersIn(entered));
		else onchange(entered === '' && field.nullable ? null : entered);
	}
	/** What isn't a number stays as it is: LedFx says so beside the field. */
	const numbersIn = (entered: string) =>
		entered
			.split(/[\s,;]+/)
			.filter(Boolean)
			.map((part) => (Number.isNaN(Number(part)) ? part : Number(part)));
</script>

{#snippet reset()}
	{#if canReset}
		<Button
			variant="ghost"
			size="icon-xs"
			class="text-muted-foreground"
			aria-label={m.field_row_reset({ label: field.label })}
			title={m.field_row_default()}
			onclick={() => onchange(field.default)}
		>
			<RotateCcwIcon />
		</Button>
	{/if}
{/snippet}

<div class="group/field @container grid gap-1.5" data-field={field.key}>
	<!--
		Where there is room, a slider sits on the line of its label: an effect has up to 25 settings,
		and more of them stay in sight next to the preview.
	-->
	<div
		class={[
			'flex min-h-8 items-center gap-x-2',
			field.kind === 'slider' && 'flex-wrap @xs:flex-nowrap'
		]}
	>
		<div
			class={[
				'flex min-w-0 flex-1 items-center',
				field.kind === 'slider' && '@xs:w-36 @xs:flex-none'
			]}
		>
			<label for={uid} id="{uid}-label" class="min-w-0 text-sm">
				{field.label}{#if field.required}<span aria-hidden="true"> *</span>{/if}
				{#if field.restart}
					<span class="text-muted-foreground">{m.field_row_restart()}</span>
				{/if}
			</label>
			{#if field.help && !helpInSight}<HelpTip label={field.label} text={field.help} />{/if}
			<div class="ml-auto">{@render reset()}</div>
		</div>
		{#if field.kind === 'slider'}
			<div class="order-last w-full @xs:order-none @xs:w-auto @xs:flex-1">
				<SliderControl
					label={field.label}
					disabled={field.readOnly}
					value={typeof value === 'number' ? value : field.min}
					min={field.min}
					max={field.max}
					step={field.step}
					percentOf={field.percentOf}
					onchange={setNumber}
				/>
			</div>
		{/if}
		{#if field.kind === 'toggle'}
			<Switch {...control} bind:checked={() => value === true, (on) => onchange(on)} />
		{:else if field.kind === 'slider'}
			<NumberInput
				{...control}
				class="w-18"
				{value}
				min={field.min}
				max={field.max}
				step={field.step}
				percentOf={field.percentOf}
				onchange={setNumber}
			/>
		{:else if field.kind === 'number'}
			<NumberInput
				{...control}
				class="w-28"
				{value}
				min={field.min}
				max={field.max}
				step={field.integer ? 1 : undefined}
				percentOf={field.percentOf}
				nullable={field.nullable}
				onchange={setNumber}
			/>
		{:else if field.kind === 'color'}
			<ColorControl {...control} label={field.label} {value} {onchange} />
		{/if}
	</div>

	{#if field.kind === 'gradient'}
		<GradientControl {...control} labelledby="{uid}-label" {value} {onchange} />
	{:else if field.kind === 'picture'}
		<PictureControl {...control} labelledby="{uid}-label" {value} {onchange} />
	{:else if field.kind === 'variant'}
		<VariantControl
			{...control}
			{field}
			options={options ?? []}
			{value}
			{sources}
			{helpInSight}
			{onchange}
		/>
	{:else if options}
		<OptionControl
			{...control}
			{options}
			{value}
			{empty}
			placeholder={m.field_row_choose()}
			{onchange}
		/>
	{:else if field.kind === 'secret'}
		<SecretControl {...control} label={field.label} {value} {isStored} {onchange} />
	{:else if ['text', 'numbers', 'reference'].includes(field.kind)}
		<Input
			{...control}
			aria-required={field.required || undefined}
			value={text}
			placeholder={field.kind === 'text' ? field.example : undefined}
			list={suggestions.length > 0 ? `${uid}-list` : undefined}
			onchange={(event) => commitText(event.currentTarget.value)}
		/>
		{#if isStored}
			<p class="mt-1.5 text-sm text-muted-foreground">
				{m.field_row_login()}
			</p>
		{/if}
		{#if suggestions.length > 0}
			<datalist id="{uid}-list">
				{#each suggestions as each (each)}<option value={each}></option>{/each}
			</datalist>
		{/if}
	{:else if field.kind === 'unsupported'}
		<output
			id={uid}
			class="overflow-x-auto rounded-md bg-muted px-3 py-2 text-xs text-muted-foreground"
		>
			{JSON.stringify(value)}
		</output>
	{/if}

	{#if field.help}
		<p id="{uid}-help" class={helpInSight ? 'text-sm text-muted-foreground' : 'sr-only'}>
			{field.help}
		</p>
	{/if}
	<ErrorText id="{uid}-error" message={error} over={past && (outside ?? past)} />
</div>
