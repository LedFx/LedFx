<!-- What works on every light at once. -->
<script lang="ts">
	import PauseIcon from '@lucide/svelte/icons/pause';
	import PlayIcon from '@lucide/svelte/icons/play';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { attempt } from '$lib/state/attempt';
	import { Draft } from '$lib/state/draft.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import SchemaForm from './schema-form/schema-form.svelte';

	const ledfx = useLedFx();

	const draft = new Draft((changes) => ledfx.api.updateConfig(changes));

	let busy = $state(false);
	async function toggle() {
		const pause = !ledfx.paused;
		busy = true;
		const failure = pause ? m.all_lights_cant_pause() : m.all_lights_cant_go_on();
		await attempt(failure, () => ledfx.api.setPaused(pause));
		busy = false;
	}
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
			onchange={(key, value) => draft.set(key, value)}
		/>
	</div>
	<Button variant={ledfx.paused ? 'default' : 'outline'} size="lg" disabled={busy} onclick={toggle}>
		{#if ledfx.paused}<PlayIcon />{m.all_lights_go_on()}{:else}<PauseIcon
			/>{m.all_lights_pause()}{/if}
	</Button>
</section>
