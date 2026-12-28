<!-- Which speaker of Music Assistant tells the song: any that plays, or one of them. -->
<script lang="ts">
	import type { Integration, Speaker } from '$lib/api/types';
	import { Skeleton } from '$lib/components/ui/skeleton';
	import { m } from '$lib/paraglide/messages.js';
	import { keepFocusIn } from '$lib/focus';
	import { Choice } from '$lib/state/choice.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Reading } from '$lib/state/reading.svelte';
	import { byName } from '$lib/text';
	import ErrorText from './error-text.svelte';
	import RadioRow from './radio-row.svelte';
	import StatusText from './status-text.svelte';
	import WhatPlays from './what-plays.svelte';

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

	/** Another address is another server, with other speakers. */
	const server = $derived(
		[integration.id, integration.config.ip_address, integration.config.port].join()
	);
	let found = $state.raw<{ on: string; speakers: Speaker[] }>();
	const speakers = $derived(found?.on === server ? found.speakers : undefined);
	const reading = new Reading(async () => {
		const on = server;
		found = { on, speakers: (await ledfx.api.speakers(integration.id)).toSorted(byName) };
	});
	/** It can lose its connection meanwhile, which the page says already. */
	const problem = $derived(isConnected ? reading.problem : undefined);
	$effect(() => {
		// Another song is a good time to look.
		void [server, ledfx.nowPlaying?.track?.title, ledfx.nowPlaying?.track?.isPaused];
		if (isConnected) return reading.follow();
	});

	const choice = new Choice<string>(m.speaker_choice_failed, (speaker) =>
		ledfx.api.updateIntegration(integration.id, { speaker })
	);
</script>

{#snippet row(id: string, label: string, speaker?: Speaker)}
	<li class="flex hover:bg-accent has-focus-visible:bg-accent">
		<RadioRow
			name="{uid}-speaker"
			{label}
			checked={id === (choice.wanted ?? chosen)}
			busy={id === choice.wanted}
			choose={() => choice.choose(id)}
		>
			{#if !isConnected}
				<!-- Nobody knows how they are now. -->
			{:else if id !== ANY && !speaker?.isThere}
				<!-- One that is off is no fault, unless it is the one that counts. -->
				<StatusText tone={id === chosen ? 'bad' : 'neutral'} text={m.shared_not_there()} />
			{:else if speaker?.isPlaying}
				<StatusText tone="good" text={m.speaker_choice_plays()} />
			{/if}
		</RadioRow>
	</li>
{/snippet}

<div class="panel">
	<!-- As high without a song: the choice below stays where it is. -->
	<div bind:this={playing} class="in-turns border-b p-4 md:px-5">
		<div class={{ invisible: !isTheirs }}><WhatPlays /></div>
		{#if !isTheirs}
			<p class="text-sm text-muted-foreground">{m.speaker_choice_silent()}</p>
		{/if}
	</div>
	<p class="p-4 text-sm text-muted-foreground md:px-5">
		{#if speakers?.length === 0}
			{m.speaker_choice_none()}
		{:else}
			{speakers || isConnected ? m.speaker_choice_about() : m.speaker_choice_later()}
		{/if}
	</p>
	<ErrorText message={problem} class="px-4 pb-4 md:px-5" />
	{#if speakers}
		<ul class="h-64 divide-y overflow-y-auto border-t">
			{@render row(ANY, m.speaker_choice_any())}
			{#each speakers as speaker (speaker.id)}
				{@render row(speaker.id, speaker.name, speaker)}
			{/each}
			{#if chosen !== ANY && !speakers.some(({ id }) => id === chosen)}
				{@render row(chosen, m.speaker_choice_gone())}
			{/if}
		</ul>
	{:else if isConnected && !problem}
		<div class="h-64 border-t p-4 md:px-5">
			<Skeleton class="h-10" />
			<span class="sr-only">{m.shared_loading()}</span>
		</div>
	{/if}
</div>
