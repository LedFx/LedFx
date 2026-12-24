<!-- What LedFx hears now, and in words whether it hears anything. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import SongPart from './song-part.svelte';
	import SoundLevel from './sound-level.svelte';

	const ledfx = useLedFx();

	let bands = $state.raw<number[]>([]);
	$effect(() => ledfx.onSpectrum((next) => (bands = next)));

	const heard = $derived(ledfx.audio.state);
	/** The last spectrum stays when LedFx stops listening. */
	const isListening = $derived(heard === 'running' || heard === 'silent');
	// When LedFx can't listen, the banner above every page says why.
	const TEXT = {
		running: m.spectrum_sound(),
		silent: m.spectrum_silence(),
		idle: m.spectrum_nothing(),
		failed: undefined
	};
	const said = $derived(heard && TEXT[heard]);
</script>

<div class="flex h-28 items-end gap-0.5 rounded-lg bg-stage p-3" aria-hidden="true">
	{#each isListening ? bands : [] as band, i (i)}
		<span
			class="flex-1 rounded-xs bg-primary"
			style:height="{Math.max(2, Math.min(1, band) * 100)}%"
		></span>
	{/each}
</div>
<SoundLevel />
<p role="status" class="mt-2 flex min-h-5 items-center gap-2 text-sm">
	{#if said}
		<span
			aria-hidden="true"
			class={['size-2 shrink-0 rounded-full', heard === 'running' ? 'bg-online' : 'bg-input']}
		></span>
		{said}
	{/if}
</p>
{#if isListening}<SongPart />{/if}
