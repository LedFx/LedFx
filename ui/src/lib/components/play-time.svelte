<!-- Where in a song or in a scene of a playlist its player is, in numbers and as a bar. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { asTime, positionAt, type Progress } from '$lib/progress';
	import TimeBar from './time-bar.svelte';

	interface Props {
		/** Not every player says it. */
		progress: Progress | undefined;
		isPaused: boolean;
	}
	let { progress, isPaused }: Props = $props();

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

{#if isPaused || time}
	<p class="text-sm text-muted-foreground tabular-nums">
		{#if !isPaused}
			{time}
		{:else if time}
			{m.play_time_paused_at({ time })}
		{:else}
			{m.play_time_paused()}
		{/if}
	</p>
{/if}
{#if progress?.duration}<TimeBar {progress} />{/if}
