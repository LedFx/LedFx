<!-- How loud it is, beside what counts as silence, so that nobody has to guess that setting. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	const ledfx = useLedFx();

	let level = $state<number | null>(null);
	$effect(() => ledfx.onSoundLevel((next) => (level = next)));
	/** On the same scale. */
	const silence = $derived(
		(ledfx.config.audio as { min_volume?: number } | undefined)?.min_volume ?? 0
	);
	const percent = (share: number) => `${Math.min(1, share) * 100}%`;
</script>

{#if level !== null}
	<!-- That sentence says it to those who don't see the bar. -->
	<div class="mt-3" aria-hidden="true">
		<div class="relative h-2 rounded-full bg-muted" data-testid="sound-level">
			<div
				class={[
					'h-full rounded-full transition-[width] duration-100',
					// As the sentence below the spectrum. LedFx waits a moment before it calls it silence.
					ledfx.audio.state === 'running' ? 'bg-primary' : 'bg-input'
				]}
				style:width={percent(level)}
			></div>
			<span
				class="absolute -inset-y-1 w-0.5 -translate-x-1/2 rounded-full bg-foreground"
				style:left={percent(silence)}
			></span>
		</div>
		<p class="mt-2 text-xs text-muted-foreground">{m.sound_level_about()}</p>
	</div>
{/if}
