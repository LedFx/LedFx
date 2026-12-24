<!-- Which speaker of Music Assistant tells the song: any that plays, or one of them. -->
<script lang="ts">
	import type { Integration, Speaker } from '$lib/api/types';
	import { Skeleton } from '$lib/components/ui/skeleton';
	import { m } from '$lib/paraglide/messages.js';
	import { keepFocusIn } from '$lib/focus';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Reading } from '$lib/state/reading.svelte';
	import { byName } from '$lib/text';
	import ErrorText from './error-text.svelte';
	import RadioRow from './radio-row.svelte';
	import StatusText from './status-text.svelte';
	import Track from './track.svelte';

	let { of: integration }: { of: Integration } = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	/** What LedFx takes for: whichever plays. */
	const ANY = '';
	const chosen = $derived(String(integration.config.speaker ?? ANY));
	const isConnected = $derived(integration.state === 'connected');
	const isTheirs = $derived(
		ledfx.nowPlaying?.source === 'music_assistant' && ledfx.nowPlaying.track !== undefined
	);
	let playing = $state<HTMLElement>();
	// It goes when the song does.
	$effect.pre(() => {
		if (!isTheirs) keepFocusIn(playing);
	});

	let speakers = $state.raw<Speaker[]>();
	const reading = new Reading(async () => {
		speakers = (await ledfx.api.speakers(integration.id)).toSorted(byName);
	});
	/** It can lose its connection meanwhile, which the page says already. */
	const problem = $derived(isConnected ? reading.problem : undefined);
	$effect(() => {
		// LedFx doesn't tell when they change. Another song is a good time to look.
		void [integration.id, ledfx.nowPlaying?.track?.title, ledfx.nowPlaying?.track?.isPaused];
		if (isConnected) void reading.read();
	});

	let choosing = $state<string>();
	async function choose(speaker: string) {
		choosing = speaker;
		await attempt(m.speaker_choice_failed(), () =>
			ledfx.api.updateIntegration(integration.id, { speaker })
		);
		choosing = undefined;
	}
</script>

{#snippet row(id: string, label: string, speaker?: Speaker)}
	<li class="flex hover:bg-accent has-focus-visible:bg-accent">
		<RadioRow
			name="{uid}-speaker"
			{label}
			checked={id === (choosing ?? chosen)}
			disabled={choosing !== undefined}
			busy={id === choosing}
			choose={() => choose(id)}
		>
			{#if id !== ANY && !speaker?.isThere}
				<!-- One that is off is no fault, unless it is the one that counts. -->
				<StatusText tone={id === chosen ? 'bad' : 'neutral'} text={m.shared_not_there()} />
			{:else if speaker?.isPlaying}
				<StatusText tone="good" text={m.speaker_choice_plays()} />
			{/if}
		</RadioRow>
	</li>
{/snippet}

<div class="panel">
	{#if isTheirs}
		<div bind:this={playing} class="border-b p-4 md:px-5"><Track /></div>
	{/if}
	<p class="p-4 text-sm text-muted-foreground md:px-5">
		{speakers || isConnected ? m.speaker_choice_about() : m.speaker_choice_later()}
	</p>
	<ErrorText message={problem} class="px-4 pb-4 md:px-5" />
	{#if speakers}
		<ul class="max-h-[60dvh] divide-y overflow-y-auto border-t">
			{@render row(ANY, m.speaker_choice_any())}
			{#each speakers as speaker (speaker.id)}
				{@render row(speaker.id, speaker.name, speaker)}
			{/each}
			{#if chosen !== ANY && !speakers.some(({ id }) => id === chosen)}
				{@render row(chosen, m.speaker_choice_gone())}
			{/if}
		</ul>
	{:else if isConnected && !problem}
		<div class="border-t p-4 md:px-5">
			<Skeleton class="h-10" />
			<span class="sr-only">{m.shared_loading()}</span>
		</div>
	{/if}
</div>
