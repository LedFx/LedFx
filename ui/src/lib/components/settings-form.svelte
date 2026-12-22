<!--
	The settings of a device or a light, new or existing. Unlike an effect's they are saved together:
	with half an address LedFx would send to the wrong place.
-->
<script lang="ts">
	import { toast } from 'svelte-sonner';
	import type { Settings } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import type { Field } from '$lib/schema/fields';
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
		/** Resolves when LedFx has them. */
		save: (changes: Settings) => Promise<void>;
	}
	let { label, action, fields, config, secrets, save }: Props = $props();
	const ledfx = useLedFx();

	let changes = $state<Settings>({});
	const submission = new Submission();

	const isNew = $derived(!config);
	// What LedFx finds out by itself is of no use before it has.
	const shown = $derived(fields.filter((field) => !(isNew && field.readOnly)));
	// Text only counts as changed when its field is left, which clicking Save does: too late for a
	// button that is still disabled. So typing counts too.
	let typed = $state(false);
	const isChanged = $derived(typed || Object.keys(changes).length > 0);
	// A reason that belongs to no setting on this form has to show somewhere.
	const problem = $derived(
		shown.some(({ key }) => key in submission.fields) ? undefined : submission.problem
	);

	function change(key: string, value: unknown) {
		changes[key] = value;
		if (value === undefined || (config && config[key] === value)) delete changes[key];
	}

	/** Puts values in the form, as if typed. Nothing is saved. */
	export function fill(values: Settings) {
		for (const [key, value] of Object.entries(values)) change(key, value);
	}

	function discard() {
		changes = {};
		typed = false;
		submission.clear();
	}

	async function submit() {
		const nothing = config && Object.keys(changes).length === 0;
		if (nothing) return discard();
		if (await submission.run(() => save($state.snapshot(changes)))) {
			discard();
			if (config) toast.success(m.shared_saved()); // a new one goes to its own page
		}
	}
</script>

<div class="contents" oninput={() => (typed = true)}>
	<SaveForm
		{label}
		{action}
		{submission}
		{problem}
		canSave={isNew || isChanged}
		isUnsaved={isChanged}
		onsave={submit}
		ondiscard={isNew ? undefined : discard}
	>
		<SchemaForm
			fields={shown}
			sources={ledfx.sources}
			{secrets}
			errors={submission.fields}
			values={{ ...config, ...changes }}
			onchange={change}
		/>
	</SaveForm>
</div>
