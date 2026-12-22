<!-- What is left to do after an import, as LedFx says. The names come back with LedFx. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import type { DeviceId, Imported, IntegrationId } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	let { imported }: { imported: Imported | undefined } = $props();
	const ledfx = useLedFx();

	/** LedFx calls its settings by the names in its config. */
	const inWords = (settings: string[]) => settings.join(', ').replaceAll('_', ' ');
	const toEnter = $derived(
		(imported?.secrets_to_enter ?? []).map(({ section, id, settings }) => ({
			id,
			name: ledfx.nameOf(id),
			settings: inWords(settings),
			to:
				section === 'devices'
					? href({ name: 'device', id: id as DeviceId })
					: href({ name: 'integration', id: id as IntegrationId })
		}))
	);
	const kept = $derived(inWords(imported?.settings_kept ?? []));
</script>

<div role="status">
	{#if toEnter.length > 0 || kept}
		<div class="mt-4 grid gap-2 panel p-4 text-sm md:p-5">
			<h3 class="font-medium">{m.imported_notes_title()}</h3>
			{#if toEnter.length > 0}
				<p>{m.imported_notes_secrets()}</p>
				<ul class="grid gap-1">
					{#each toEnter as { id, name, settings, to } (id)}
						{#if name}
							<li>
								<ParaglideMessage message={m.imported_notes_line} inputs={{ name, settings }}>
									{#snippet link({ children })}
										<a href={to} class="text-link">{@render children?.()}</a>
									{/snippet}
								</ParaglideMessage>
							</li>
						{/if}
					{/each}
				</ul>
			{/if}
			{#if kept}
				<p class="text-muted-foreground">
					{m.imported_notes_kept({ settings: kept })}
				</p>
			{/if}
		</div>
	{/if}
</div>
