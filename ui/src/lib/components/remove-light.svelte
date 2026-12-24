<!-- Removes a light that somebody made. A device's own light, and those for its parts, go with the device. -->
<script lang="ts">
	import type { Virtual } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { removalSentences } from '$lib/removal';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import RemovalList from './removal-list.svelte';
	import RemoveDialog from './remove-dialog.svelte';

	let { open = $bindable(), light }: { open: boolean; light: Virtual } = $props();
	const ledfx = useLedFx();
	const id = $derived(light.id);
</script>

<RemoveDialog
	bind:open
	name={light.name}
	description={m.light_settings_remove_about()}
	remove={() => ledfx.api.removeVirtual(id)}
	next={{ name: 'lights' }}
>
	<RemovalList
		sentences={ledfx.api
			.lightRemoval(id)
			.then((removal) => removalSentences(removal, ledfx.nameOf))}
	/>
</RemoveDialog>
