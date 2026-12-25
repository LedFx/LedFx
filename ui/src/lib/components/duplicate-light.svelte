<!-- Makes a second light like this one, under a name that is asked for. -->
<script lang="ts">
	import type { Virtual } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, router } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NameDialog from './name-dialog.svelte';

	let { open = $bindable(), light }: { open: boolean; light: Virtual } = $props();
	const ledfx = useLedFx();

	const description = $derived(
		light.effect ? m.duplicate_light_about_effect() : m.duplicate_light_about()
	);

	async function save(name: string) {
		const from = router.current;
		const id = await ledfx.api.duplicateLight(light.id, name);
		goTo({ name: 'light', id }, { from });
	}
</script>

<NameDialog
	bind:open
	title={m.action_duplicate_name({ name: light.name })}
	{description}
	initial={m.duplicate_light_name({ name: light.name })}
	taken={ledfx.namesOfLights}
	{save}
/>
