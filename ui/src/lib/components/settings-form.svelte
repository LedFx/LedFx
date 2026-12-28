<!--
	The settings of a device or a light, new or existing. Unlike an effect's they are saved together:
	with half an address LedFx would send to the wrong place.
-->
<script lang="ts">
	import { toast } from 'svelte-sonner';
	import type { Settings } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { withNeeds, type Field } from '$lib/schema/fields';
	import { outsideLimits } from '$lib/schema/limits';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import SaveForm from './save-form.svelte';
	import SchemaForm from './schema-form/schema-form.svelte';

	interface Props {
		label: string;
		action?: string;
		fields: Field[];
		/** The settings it has. Without them it is new. */
		config?: Settings;
		/** The secrets that LedFx has: they aren't in config. */
		secrets?: string[];
		/** What was entered stays after save, which only begins something with it. */
		keeps?: boolean;
		helpInSight?: boolean;
		/** What came of a setting as it is saved, below it until somebody changes it. */
		notes?: Readonly<Record<string, string | undefined>>;
		/** Resolves when LedFx has them. */
		save: (changes: Settings) => Promise<void>;
	}
	let {
		label,
		action,
		fields,
		config,
		secrets,
		keeps = false,
		helpInSight,
		notes = {},
		save
	}: Props = $props();
	const ledfx = useLedFx();

	let changes = $state<Settings>({});
	const submission = new Submission();

	const isNew = $derived(!config);
	// What LedFx finds out by itself is of no use before it has.
	const shown = $derived(fields.filter((field) => !(isNew && field.readOnly)));
	// Text only counts as changed when its field is left, which clicking Save does: too late for a
	// button that is still disabled. So typing counts too.
	let typed = $state(false);
	/** The setting that somebody types in now: what it will be isn't known yet. */
	let typedIn = $state<string>();
	const isChanged = $derived(typed || Object.keys(changes).length > 0);
	/** What was entered and can't be saved, said here because LedFx may count in another unit. */
	const outside = $derived(
		Object.fromEntries(
			shown.flatMap((field) => {
				if (field.kind !== 'number' && field.kind !== 'slider') return [];
				if (field.key === typedIn) return [];
				const reason = outsideLimits(changes[field.key], field);
				return reason ? [[field.key, reason]] : [];
			})
		)
	);
	// A reason that belongs to no setting on this form has to show somewhere.
	const problem = $derived(submission.unplaced((name) => shown.some(({ key }) => key === name)));

	const needed = () =>
		withNeeds(shown, { ...config, ...changes }).flatMap((field) =>
			field.required ? [field.key] : []
		);

	function change(key: string, value: unknown) {
		const before = needed();
		changes[key] = value;
		if (value === undefined || (config && config[key] === value)) delete changes[key];
		const after = needed();
		submission.forget(key, ...before.filter((each) => !after.includes(each)));
	}

	/** Puts values in the form, as if typed. Nothing is saved. */
	export function fill(values: Settings) {
		for (const [key, value] of Object.entries(values)) change(key, value);
	}

	// A reason goes as soon as somebody types: a box says change only when it is left, often by
	// pressing a button, which would then move away from under the pointer.
	function typing({ target }: Event) {
		typed = true;
		typedIn = (target as Element).closest<HTMLElement>('[data-field]')?.dataset.field;
		if (typedIn) submission.forget(typedIn);
	}
	function endTyping() {
		typed = false;
		typedIn = undefined;
	}

	function discard() {
		changes = {};
		endTyping();
		submission.clear();
	}

	async function submit() {
		typedIn = undefined; // Enter saves without leaving the field
		if (Object.keys(outside).length > 0) return;
		const nothing = config && Object.keys(changes).length === 0;
		if (nothing) return discard();
		if ((await submission.run(() => save($state.snapshot(changes)))) && !keeps) {
			discard();
			if (config) toast.success(m.shared_saved()); // a new one goes to its own page
		}
	}
</script>

<!-- A field that is left has told its value, if it is another: what was typed counts no more by itself. -->
<div class="contents" oninput={typing} onfocusout={endTyping}>
	<SaveForm
		{label}
		{action}
		{submission}
		{problem}
		canSave={(isNew || isChanged) && Object.keys(outside).length === 0}
		isUnsaved={isChanged && !keeps}
		onsave={submit}
		ondiscard={isNew ? undefined : discard}
	>
		<SchemaForm
			fields={shown}
			sources={ledfx.sources}
			{secrets}
			{helpInSight}
			errors={{ ...submission.fields, ...outside }}
			values={{ ...config, ...changes }}
			onchange={change}
		>
			{#snippet wrap(field, row)}
				{@render row()}
				{#if notes[field.key] && !(field.key in changes)}
					<p class="text-sm text-muted-foreground">{notes[field.key]}</p>
				{/if}
			{/snippet}
		</SchemaForm>
	</SaveForm>
</div>
