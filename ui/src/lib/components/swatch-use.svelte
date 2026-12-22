<!-- What follows a colour or gradient, by name. Nothing when nothing does. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { SwatchUse } from '$lib/api/types';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	/** Leave out what is shown elsewhere. */
	let { use }: { use: Partial<SwatchUse> } = $props();
	const ledfx = useLedFx();
</script>

<ul class="grid gap-1.5 text-sm empty:hidden" aria-label={m.swatch_use_label()}>
	{#each use.lights as id (id)}
		<li>
			<a href={href({ name: 'light', id })} class="text-link">{ledfx.nameOf(id)}</a>
		</li>
	{/each}
	{#each use.scenes as id (id)}
		{@render entry(ledfx.scene(id)?.name ?? '', m.swatch_use_scene())}
	{/each}
	{#each use.effects as type (type)}
		{@render entry(ledfx.effectName(type), m.swatch_use_saved_effect())}
	{/each}
	{#each use.presets as { effect, name } (effect + name)}
		{@render entry(name, m.swatch_use_preset({ effect: ledfx.effectName(effect) }))}
	{/each}
</ul>

{#snippet entry(name: string, what: string)}
	<li>
		<span class="font-medium">{name}</span>
		<span class="text-muted-foreground">{what}</span>
	</li>
{/snippet}
