<!-- How much of its time something has played. -->
<script lang="ts">
	import { positionAt, type Progress } from '$lib/progress';

	let { progress }: { progress: Progress } = $props();
</script>

{#if progress.duration}
	<div class="mt-1.5 h-0.5 overflow-hidden rounded-full bg-muted">
		{#key progress}
			<div
				aria-hidden="true"
				class="time h-full origin-left bg-primary"
				style:animation-duration="{progress.duration}ms"
				style:animation-delay="{-positionAt(progress, performance.now())}ms"
				style:animation-play-state={progress.isPlaying ? 'running' : 'paused'}
			></div>
		{/key}
	</div>
{/if}

<style>
	.time {
		animation: fill linear both;
	}
	@keyframes fill {
		from {
			transform: scaleX(0);
		}
	}
</style>
