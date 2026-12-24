<script lang="ts">
	import PageSection from '$lib/components/page-section.svelte';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import type { AudioInput } from '$lib/api/types';
	import ConfigSection from '$lib/components/config-section.svelte';
	import EmptyState from '$lib/components/empty-state.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import ReactMore from '$lib/components/react-more.svelte';
	import Spectrum from '$lib/components/spectrum.svelte';
	import StatusText from '$lib/components/status-text.svelte';
	import Track from '$lib/components/track.svelte';
	import TroubleBox from '$lib/components/trouble-box.svelte';
	import WarmSilence from '$lib/components/warm-silence.svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	const ledfx = useLedFx();
	const audio = $derived(ledfx.audio);
	let choosing = $state<string>();

	const serverOf = ({ id }: AudioInput) => ledfx.soundServers.find(({ input }) => input === id);

	async function choose(input: AudioInput) {
		choosing = input.id;
		await attempt(m.audio_input_refused({ name: input.name }), () => ledfx.api.chooseInput(input));
		choosing = undefined;
	}
</script>

<PageHeader title={m.page_audio()} summary={m.audio_summary()}>
	<Button href={href({ name: 'add-sound-server' })} size="lg">
		<PlusIcon />{m.page_add_sound_server()}
	</Button>
</PageHeader>

<div class="grid gap-6 lg:grid-cols-2 lg:grid-rows-[auto_1fr]">
	<PageSection title={m.audio_input()}>
		<!-- When it hears nothing at all, the notice above every page says why. -->
		{#if audio.reason && audio.state !== 'failed'}
			<TroubleBox class="mb-3">{audio.reason}</TroubleBox>
		{:else if audio.chosen?.available === false}
			<TroubleBox class="mb-3">{m.audio_input_gone({ name: audio.chosen.name })}</TroubleBox>
		{/if}
		{#if audio.inputs.length > 0}
			<ul class="max-h-[60dvh] divide-y overflow-y-auto panel">
				{#each audio.inputs as input (input.id)}
					{const server = $derived(serverOf(input))}
					<li class="flex items-center hover:bg-accent has-focus-visible:bg-accent">
						<label
							aria-busy={input.id === choosing}
							class="flex min-h-11 min-w-0 flex-1 cursor-pointer items-center gap-3 px-4 py-2 text-sm aria-busy:animate-pulse"
						>
							<input
								type="radio"
								name="input"
								class="size-4 shrink-0 accent-primary"
								checked={input.id === (choosing ?? audio.chosen?.id)}
								disabled={choosing !== undefined || !input.available}
								onchange={() => choose(input)}
							/>
							<span class="min-w-0 flex-1 font-medium break-words">{input.name}</span>
							{#if input.available}
								<span class="text-muted-foreground">{input.system}</span>
							{:else}
								<StatusText tone="bad" text={m.shared_not_there()} />
							{/if}
						</label>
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
		<div class="grid gap-4 panel p-4 md:p-5">
			<Track />
			<a href={href({ name: 'now-playing' })} class="justify-self-start text-sm text-link">
				{m.audio_show_on_lights()}
			</a>
		</div>
	</PageSection>

	<PageSection title={m.audio_bands()}>
		<div class="panel p-4 md:p-5"><ConfigSection section="melbanks" /></div>
	</PageSection>
</div>
