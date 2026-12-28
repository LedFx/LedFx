<!-- Which part of a song LedFx hears: none of them while it is silent, or doesn't listen. -->
<script lang="ts">
	import type { SongPart } from '$lib/api/live';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	const ledfx = useLedFx();

	let part = $state<SongPart | null>(null);
	$effect(() => ledfx.onSongPart((next) => (part = next)));

	const PARTS: Record<SongPart, string> = {
		normal: m.song_part_normal(),
		build: m.song_part_build(),
		drop: m.song_part_drop(),
		breakdown: m.song_part_breakdown()
	};
</script>

<div class="mt-3 text-sm" role="group" aria-label={m.song_part_label()}>
	<ul class="flex flex-wrap gap-1">
		{#each Object.entries(PARTS) as [key, name] (key)}
			{const isNow = $derived(key === part)}
			<li
				aria-current={isNow ? 'true' : undefined}
				class={[
					'flex-auto rounded-md px-2 py-1 text-center',
					isNow ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground'
				]}
			>
				{name}
			</li>
		{/each}
	</ul>
	<p class="mt-2 text-xs text-muted-foreground">{m.song_part_about()}</p>
</div>
