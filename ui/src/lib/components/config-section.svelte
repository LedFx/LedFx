<!-- The settings in one section of LedFx's config. Each applies as it changes. -->
<script lang="ts">
	import type { ConfigSection, Settings } from '$lib/api/types';
	import { Draft } from '$lib/state/draft.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import SchemaForm from './schema-form/schema-form.svelte';

	let { section }: { section: ConfigSection } = $props();
	const ledfx = useLedFx();

	const draft = new Draft(async (changes) => {
		await ledfx.api.updateConfig({ [section]: changes });
	});
</script>

<SchemaForm
	fields={ledfx.fieldsOf(ledfx.settings[section])}
	sources={ledfx.sources}
	values={draft.over((ledfx.config[section] ?? {}) as Settings)}
	errors={draft.errors}
	past={draft.past}
	helpInSight
	onchange={(key, value) => draft.set(key, value)}
/>
