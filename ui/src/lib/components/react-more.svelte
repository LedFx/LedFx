<!-- What helps when the lights react too little. There is no one setting for that. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';
	import LightChip from './light-chip.svelte';

	const ledfx = useLedFx();
	const lights = $derived(ledfx.virtuals.filter(({ effect }) => effect).toSorted(byName));
</script>

<section aria-labelledby="react-more" class="grid grid-cols-1 gap-2 text-sm">
	<h3 id="react-more" class="font-medium">{m.react_more_title()}</h3>
	<ul class="grid list-disc gap-1 pl-5 text-muted-foreground">
		<li>{m.react_more_input()}</li>
		<li>{m.react_more_quiet()}</li>
		<li>{m.react_more_effect()}</li>
	</ul>
	{#if lights.length > 0}
		<ul class="mt-1 flex flex-wrap gap-1.5" aria-label={m.react_more_lights()}>
			{#each lights as light (light.id)}<li class="max-w-full"><LightChip {light} /></li>{/each}
		</ul>
	{/if}
</section>
