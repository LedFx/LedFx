<!-- Where in the track its player is. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { NowPlaying } from '$lib/api/types';
	import { asTime, positionAt } from '$lib/progress';
	import TimeBar from './time-bar.svelte';

	let { track }: { track: NonNullable<NowPlaying['track']> } = $props();
	const progress = $derived(track.progress);

	let now = $state(performance.now());
	$effect(() => {
		if (!progress?.isPlaying) return;
		// Often enough that a second is never skipped.
		const timer = setInterval(() => (now = performance.now()), 250);
		return () => clearInterval(timer);
	});
	const time = $derived(
		progress &&
			[positionAt(progress, now), progress.duration]
				.filter((each) => each !== undefined)
				.map(asTime)
				.join(' / ')
	);
</script>

{#if track.isPaused || time}
	<p class="text-sm text-muted-foreground tabular-nums">
		{#if !track.isPaused}
			{time}
		{:else if time}
			{m.track_paused_at({ time })}
		{:else}
			{m.track_paused()}
		{/if}
	</p>
{/if}
{#if progress?.duration}
	<div class="relative mt-1.5 h-0.5 overflow-hidden rounded-full bg-muted">
		<TimeBar {progress} />
	</div>
{/if}
