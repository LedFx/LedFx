<!-- How long something has been running. It isn't read out each second. -->
<script lang="ts">
	import { asTime, positionAt, type Progress } from '$lib/progress';

	let { progress }: { progress: Progress } = $props();
	let now = $state(performance.now());
	$effect(() => {
		if (!progress.isPlaying) return;
		// Often enough that a second is never skipped.
		const timer = setInterval(() => (now = performance.now()), 250);
		return () => clearInterval(timer);
	});
</script>

<span class="tabular-nums" aria-hidden="true">{asTime(positionAt(progress, now))}</span>
