<!-- Says that somebody is trying something out on a light, and ends that. -->
<script lang="ts">
	import type { Virtual } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import ByItself from './by-itself.svelte';

	let { light }: { light: Virtual } = $props();
	const ledfx = useLedFx();
</script>

<div role="status">
	<ByItself when={!!light.draft} says={m.draft_note_about()}>
		{#if light.draft}
			{const { id } = $derived(light.draft)}
			<div class="mt-2 flex flex-wrap items-center justify-between gap-2 text-sm">
				<p>{m.draft_note_about()}</p>
				<Button
					variant="outline"
					class="max-w-full"
					onclick={() => attempt(m.draft_note_failed(), () => ledfx.api.moveDraft(id, null))}
				>
					<span class="truncate">
						{light.effect
							? m.draft_bar_put_back({ name: ledfx.effectName(light.effect.type) })
							: m.draft_bar_turn_off({ light: light.name })}
					</span>
				</Button>
			</div>
		{/if}
	</ByItself>
</div>
