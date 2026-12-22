<!-- Removes a light that somebody made. A device's own light, and those for its parts, go with the device. -->
<script lang="ts">
	import type { Virtual } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { removalSentences } from '$lib/removal';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import RemovalList from './removal-list.svelte';
	import RemoveButton from './remove-button.svelte';

	let { light, inMenu }: { light: Virtual; inMenu?: boolean } = $props();
	const ledfx = useLedFx();
	const id = $derived(light.id);
</script>

{#if !light.device_id && !light.auto_generated}
	<RemoveButton
		name={light.name}
		description={m.light_settings_remove_about()}
		remove={() => ledfx.api.removeVirtual(id)}
		next={{ name: 'lights' }}
		{inMenu}
	>
		<RemovalList
			sentences={ledfx.api
				.lightRemoval(id)
				.then((removal) => removalSentences(removal, ledfx.nameOf))}
		/>
	</RemoveButton>
{/if}
