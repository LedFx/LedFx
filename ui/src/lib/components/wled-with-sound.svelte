<!-- A WLED that can get the sound: whether it does, what it still needs, and a button for that. -->
<script lang="ts">
	import { isGone, messageOf } from '$lib/api/errors';
	import type { WledWithSound } from '$lib/api/v2/integrations';
	import type { Device, IntegrationId } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { Checkbox } from '$lib/components/ui/checkbox';
	import * as Dialog from '$lib/components/ui/dialog';
	import { Label } from '$lib/components/ui/label';
	import { keepFocus } from '$lib/focus';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import { listed } from '$lib/text';
	import { toneOf } from '$lib/wled-sound';
	import ErrorText from './error-text.svelte';
	import StatusText from './status-text.svelte';
	import WledEffects from './wled-effects.svelte';

	interface Props {
		device: Device;
		/** The integration that sends. */
		from: IntegrationId;
		isChosen: boolean;
		onchoose: (isChosen: boolean) => void;
		/** How it is with it. Not there until LedFx sends to it. */
		sound?: WledWithSound;
	}
	let { device, from, isChosen, onchoose, sound }: Props = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	const CHANGES = {
		enabled: () => m.wled_with_sound_change_enabled(),
		mode: () => m.wled_with_sound_change_mode(),
		port: (port: unknown) => m.wled_with_sound_change_port({ port: String(port) })
	};
	const changes = $derived(sound?.changes ?? []);
	/** Its settings are right, and it doesn't use them yet. */
	const wantsRestart = $derived(sound?.state === 'not_hearing' && changes.length === 0);
	const hasToDo = $derived(isChosen && (changes.length > 0 || wantsRestart));
	const isRestarting = $derived(sound?.state === 'restarting');
	const tone = $derived(sound ? toneOf(sound) : 'bad');

	/** Chosen here: LedFx says a moment later how it is with it. */
	let isNew = $state(false);
	/** As high as it was, so that the rows below stay while this one is set up. */
	let most = $state(0);

	let choosing = $state(false);

	const submission = new Submission();
	const setUp = () => submission.run(() => ledfx.api.setUpWled(from, device.id));

	/** How the last set-up ended, whoever started it. */
	let ended = $state.raw<{ problem?: string; alsoChanged?: string[] }>({});
	const job = $derived(sound?.setUpJob);
	$effect(() => {
		ended = {};
		if (!job) return;
		const page = new AbortController();
		const end = (how: typeof ended) => {
			if (!page.signal.aborted) ended = how;
		};
		ledfx.api.endOfSetUp(job, page.signal).then(
			(alsoChanged) => end({ alsoChanged }),
			// LedFx keeps only the latest jobs.
			(error) => end(isGone(error) ? {} : { problem: messageOf(error) })
		);
		return () => page.abort();
	});
	/** Why it failed says nothing more once the WLED is fine, or is set up again. */
	const problem = $derived(
		(tone === 'bad' || hasToDo) && !isRestarting ? (submission.problem ?? ended.problem) : undefined
	);
	let button = $state<HTMLElement | null>(null);
	// It goes once LedFx sees that nothing is left to do.
	$effect.pre(() => {
		if (!hasToDo && button && button === document.activeElement) void keepFocus();
	});
</script>

<li class="grid gap-2 p-4 text-sm md:px-5">
	<div class="flex min-h-8 items-center justify-between gap-3">
		<Label class="min-w-0 flex-1 gap-3">
			<Checkbox
				bind:checked={
					() => isChosen,
					(is) => {
						isNew = is;
						onchoose(is);
					}
				}
			/>
			<span id="{uid}-name" class="truncate">{device.name}</span>
		</Label>
		<a
			href={href({ name: 'device', id: device.id })}
			id="{uid}-open"
			aria-labelledby="{uid}-open {uid}-name"
			class="shrink-0 text-link"
		>
			{m.wled_with_sound_device()}
		</a>
	</div>
	{#if isChosen && (sound || isNew)}
		<div
			class={['grid content-start gap-2 pl-7', isNew && 'min-h-40']}
			style:min-height={most ? `${most}px` : undefined}
			bind:offsetHeight={null, (height: number) => (most = Math.max(most, height))}
		>
			{#if sound}
				<div role="status">
					{#if isRestarting}
						<StatusText tone="neutral" text={m.wled_with_sound_busy()} />
						<p class="pl-4 text-muted-foreground">{sound.reason}</p>
					{:else}
						<StatusText {tone} text={sound.reason} />
					{/if}
				</div>
				{#if hasToDo}
					{#if changes.length > 0}
						<div class="text-muted-foreground">
							<p>{m.wled_with_sound_changes()}</p>
							<ul class="list-disc pl-5">
								{#each changes as { setting, then } (setting)}<li>
										{CHANGES[setting](then)}
									</li>{/each}
							</ul>
						</div>
					{/if}
					<p class="text-muted-foreground">{m.wled_with_sound_restarts()}</p>
					<Button
						bind:ref={button}
						variant="outline"
						class="justify-self-start"
						id="{uid}-set-up"
						aria-labelledby="{uid}-set-up {uid}-name"
						disabled={submission.busy}
						onclick={setUp}
					>
						{wantsRestart ? m.wled_with_sound_restart() : m.wled_with_sound_set_up()}
					</Button>
				{/if}
				{#if tone !== 'bad' && !isRestarting}
					<Button
						variant="outline"
						class="justify-self-start"
						id="{uid}-effect"
						aria-labelledby="{uid}-effect {uid}-name"
						onclick={() => (choosing = true)}
					>
						{m.wled_with_sound_effect()}
					</Button>
				{/if}
				{#if ended.alsoChanged?.length}
					<p role="alert">{m.wled_with_sound_also({ settings: listed(ended.alsoChanged) })}</p>
				{/if}
			{/if}
			<ErrorText message={problem} />
		</div>
	{/if}
</li>

<Dialog.Root bind:open={choosing}>
	<Dialog.Content class="flex max-h-[85dvh] flex-col overflow-y-auto">
		<Dialog.Header>
			<Dialog.Title>{m.wled_effects_title({ name: device.name })}</Dialog.Title>
			<Dialog.Description>{m.wled_effects_about()}</Dialog.Description>
		</Dialog.Header>
		<WledEffects device={device.id} {from} isLit={sound?.isLit ?? false} />
	</Dialog.Content>
</Dialog.Root>
