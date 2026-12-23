<!-- What uses something, by name. Nothing when nothing does. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Use } from '$lib/api/types';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	/** Leave out what is shown elsewhere. */
	let { use }: { use: Partial<Use> } = $props();
	const ledfx = useLedFx();
</script>

<ul class="grid gap-1.5 text-sm empty:hidden" aria-label={m.use_list_label()}>
	{#each use.lights as id (id)}
		<li>
			<a href={href({ name: 'light', id })} class="text-link">{ledfx.nameOf(id)}</a>
		</li>
	{/each}
	{#each use.scenes as id (id)}
		{@render entry(ledfx.scene(id)?.name ?? '', m.use_list_scene())}
	{/each}
	{#each use.playlists as id (id)}
		{@render entry(ledfx.playlist(id)?.name ?? '', m.use_list_playlist())}
	{/each}
	{#each use.effects as type (type)}
		<li>
			<a href={href({ name: 'own-effects' })} class="text-link">{ledfx.effectName(type)}</a>
			<span class="text-muted-foreground">{m.use_list_saved_effect()}</span>
		</li>
	{/each}
	{#each use.presets as { effect, name } (effect + name)}
		{@render entry(name, m.use_list_preset({ effect: ledfx.effectName(effect) }))}
	{/each}
</ul>

{#snippet entry(name: string, what: string)}
	<li>
		<span class="font-medium">{name}</span>
		<span class="text-muted-foreground">{what}</span>
	</li>
{/snippet}
