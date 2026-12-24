<!-- The track that plays, as its source names it. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import MusicIcon from '@lucide/svelte/icons/music';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import TrackTime from './track-time.svelte';

	const ledfx = useLedFx();
	const track = $derived(ledfx.nowPlaying?.track);
	const cover = $derived(ledfx.nowPlaying?.cover);
	/** The address of a cover that didn't come. */
	let missing = $state<string>();
</script>

<div class="flex min-w-0 items-center gap-4" role="group" aria-label={m.page_now_playing()}>
	{#if track && cover && cover !== missing}
		<img
			src={cover}
			alt=""
			class="size-16 shrink-0 rounded-lg bg-muted object-cover"
			onerror={() => (missing = cover)}
		/>
	{:else}
		<span class="grid size-16 shrink-0 place-items-center rounded-lg bg-muted">
			<MusicIcon class="size-6 text-muted-foreground" aria-hidden="true" />
		</span>
	{/if}
	{#if track}
		<div class="min-w-0 flex-1">
			<p class="truncate font-medium">{track.title}</p>
			<p class="truncate text-sm text-muted-foreground">{track.about}</p>
			<TrackTime {track} />
		</div>
	{:else}
		<p class="text-sm text-muted-foreground">
			{m.track_nothing()}
		</p>
	{/if}
</div>
