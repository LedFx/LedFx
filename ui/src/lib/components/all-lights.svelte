<!-- What works on every light at once. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { Draft } from '$lib/state/draft.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import LightsOffButton from './lights-off-button.svelte';
	import SchemaForm from './schema-form/schema-form.svelte';

	const ledfx = useLedFx();

	const draft = new Draft((changes) => ledfx.api.updateConfig(changes));
</script>

<section
	aria-label={m.shared_all_lights()}
	class="mb-6 flex flex-wrap items-center justify-between gap-x-8 gap-y-3 panel px-4 py-3"
>
	<div class="min-w-64 flex-1 sm:max-w-md">
		<SchemaForm
			fields={ledfx.fieldsOf(ledfx.settings.lights)}
			values={draft.over(ledfx.config)}
			errors={draft.errors}
			past={draft.past}
			onchange={(key, value) => draft.set(key, value)}
		/>
	</div>
	<LightsOffButton />
</section>
