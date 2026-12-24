<!-- How much of its time something has played, at the bottom of what is around it. -->
<script lang="ts">
	import { positionAt, type Progress } from '$lib/progress';

	let { progress }: { progress: Progress } = $props();
</script>

{#if progress.duration}
	{#key progress}
		<div
			aria-hidden="true"
			class="time absolute inset-x-0 bottom-0 h-0.5 origin-left bg-primary"
			style:animation-duration="{progress.duration}ms"
			style:animation-delay="{-positionAt(progress, performance.now())}ms"
			style:animation-play-state={progress.isPlaying ? 'running' : 'paused'}
		></div>
	{/key}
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
