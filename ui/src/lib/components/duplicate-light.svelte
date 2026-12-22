<!-- Makes a second light like this one, under a name that is asked for. -->
<script lang="ts">
	import CopyIcon from '@lucide/svelte/icons/copy';
	import type { Virtual } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NameDialog from './name-dialog.svelte';

	let { light }: { light: Virtual } = $props();
	const ledfx = useLedFx();
	let open = $state(false);

	const description = $derived(
		light.effect ? m.duplicate_light_about_effect() : m.duplicate_light_about()
	);

	async function save(name: string) {
		goTo({ name: 'light', id: await ledfx.api.duplicateLight(light.id, name) });
	}
</script>

<Button variant="ghost" size="lg" class="text-muted-foreground" onclick={() => (open = true)}>
	<CopyIcon />{m.duplicate_light_button()}
</Button>
<NameDialog
	bind:open
	title={m.duplicate_light_title({ name: light.name })}
	{description}
	initial={m.duplicate_light_name({ name: light.name })}
	taken={ledfx.namesOfLights}
	{save}
/>
