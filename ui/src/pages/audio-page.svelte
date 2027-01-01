<script lang="ts">
	import PageSection from '$lib/components/page-section.svelte';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import type { AudioInput } from '$lib/api/types';
	import ByItself from '$lib/components/by-itself.svelte';
	import ConfigSection from '$lib/components/config-section.svelte';
	import EmptyState from '$lib/components/empty-state.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import RadioRow from '$lib/components/radio-row.svelte';
	import ReactMore from '$lib/components/react-more.svelte';
	import Spectrum from '$lib/components/spectrum.svelte';
	import StatusText from '$lib/components/status-text.svelte';
	import TroubleBox from '$lib/components/trouble-box.svelte';
	import WarmSilence from '$lib/components/warm-silence.svelte';
	import WhatPlays from '$lib/components/what-plays.svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { Choice } from '$lib/state/choice.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { keptOrder } from '$lib/text';

	const ledfx = useLedFx();
	const audio = $derived(ledfx.audio);
	const trouble = $derived.by(() => {
		if (audio.reason && audio.state !== 'failed') return audio.reason;
		if (audio.chosen?.available === false) return m.audio_input_gone({ name: audio.chosen.name });
	});
	const inOrder = keptOrder<AudioInput>({ by: () => 0 });
	const inputs = $derived(inOrder(audio.inputs));
	const choice = new Choice<AudioInput>(
		({ name }) => m.audio_input_refused({ name }),
		(input) => ledfx.api.chooseInput(input)
	);

	const serverOf = ({ id }: AudioInput) => ledfx.soundServers.find(({ input }) => input === id);
</script>

<PageHeader title={m.page_audio()} summary={m.audio_summary()}>
	<Button href={href({ name: 'add-sound-server' })} size="lg">
		<PlusIcon />{m.page_add_sound_server()}
	</Button>
</PageHeader>

<div class="grid gap-6 lg:grid-cols-2 lg:grid-rows-[auto_1fr]">
	<PageSection title={m.audio_input()}>
		<!-- When it hears nothing at all, the notice above every page says why. -->
		<ByItself when={!!trouble} says={audio.state === 'failed' ? undefined : trouble} isBad>
			<TroubleBox class="mb-3">{trouble}</TroubleBox>
		</ByItself>
		{#if inputs.length > 0}
			<ul class="max-h-[60dvh] divide-y overflow-y-auto panel">
				{#each inputs as input (input.id)}
					{const server = $derived(serverOf(input))}
					<li class="flex items-center hover:bg-accent has-focus-visible:bg-accent">
						<RadioRow
							name="input"
							label={input.name}
							checked={input.id === (choice.wanted ?? audio.chosen)?.id}
							disabled={!input.available}
							busy={input.id === choice.wanted?.id}
							choose={() => choice.choose(input)}
						>
							{#if input.available}
								<span class="text-muted-foreground">{input.system}</span>
							{:else}
								<StatusText tone="bad" text={m.shared_not_there()} />
							{/if}
						</RadioRow>
						{#if server}
							<a
								href={href({ name: 'sound-server', id: server.key })}
								class="flex min-h-11 items-center pr-4 text-sm text-link"
								aria-label={m.audio_server_settings_of({ name: input.name })}
							>
								{m.audio_server_settings()}
							</a>
						{/if}
					</li>
				{/each}
			</ul>
		{:else}
			<EmptyState title={m.audio_no_inputs()}>{m.audio_no_inputs_about()}</EmptyState>
		{/if}
	</PageSection>

	<PageSection class="lg:row-span-2" title={m.audio_hears()}>
		<div class="panel p-4 md:p-5">
			<Spectrum />
			<div class="mt-4 border-t pt-4">
				{#if audio.beatReason}
					<p class="mb-4 text-sm text-muted-foreground">{audio.beatReason}</p>
				{/if}
				<ConfigSection section="audio" />
			</div>
			<div class="mt-4 border-t pt-4"><ReactMore /></div>
		</div>
	</PageSection>

	<PageSection title={m.audio_silence()}>
		<div class="panel p-4 md:p-5">
			<ConfigSection section="silence_scene" />
			<WarmSilence />
		</div>
	</PageSection>

	<PageSection title={m.page_now_playing()}>
		<div class="panel p-4 md:p-5"><WhatPlays /></div>
	</PageSection>

	<PageSection title={m.audio_bands()}>
		<div class="panel p-4 md:p-5"><ConfigSection section="melbanks" /></div>
	</PageSection>
</div>
