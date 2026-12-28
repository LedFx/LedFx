<!-- What LedFx hears now, and in words whether it hears anything. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import SongPart from './song-part.svelte';
	import SoundLevel from './sound-level.svelte';
	import StatusText from './status-text.svelte';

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
		idle: m.spectrum_nothing()
	};
	const said = $derived(heard && heard !== 'failed' ? TEXT[heard] : undefined);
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
<div class="mt-2 in-turns">
	<div role="status">
		{#if said}<StatusText tone={heard === 'running' ? 'good' : 'neutral'} text={said} />{/if}
	</div>
	{#each Object.values(TEXT) as text (text)}
		<div class="invisible" aria-hidden="true"><StatusText tone="neutral" {text} /></div>
	{/each}
</div>
<SongPart />
