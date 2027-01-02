<!-- What the buttons and faders of a program or a desk do, and what comes from them. -->
<script lang="ts">
	import type { Integration, OscDraft, OscHeard, OscLink, OscLive } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { Finder, isInTheWay } from '$lib/osc';
	import { m } from '$lib/paraglide/messages.js';
	import { connection } from '$lib/state/connection.svelte';
	import { Reading } from '$lib/state/reading.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { numberAsSent, timeOfDay, withStop } from '$lib/text';
	import ByItself from './by-itself.svelte';
	import ErrorText from './error-text.svelte';
	import LinkList from './link-list.svelte';
	import OscLinkDialog from './osc-link-dialog.svelte';
	import StatusText from './status-text.svelte';
	import TroubleBox from './trouble-box.svelte';

	let { of: integration }: { of: Integration } = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	let links = $state.raw<OscLink[]>();
	const reading = new Reading(async () => {
		links = await ledfx.api.oscLinks();
	});
	$effect(() => {
		void connection.times; // what changed while LedFx was gone
		void reading.read();
		return ledfx.onControlsChanged(reading.read);
	});

	const id = $derived(integration.id);
	let live = $state.raw<OscLive>();
	/** What somebody used last. A clock that comes all the time doesn't take its place. */
	let used = $state<string>();
	$effect(() => {
		const finder = new Finder();
		used = undefined;
		return ledfx.onOsc(id, (next) => {
			live = next;
			used = finder.used(next.messages) ?? used;
		});
	});
	const isListening = $derived(integration.state === 'connected');
	const last = $derived(
		live?.messages.find(({ message }) => message === used) ?? live?.messages[0]
	);

	let editing = $state(false);
	let edited = $state.raw<OscLink>();
	/** Of a new one, when it is known already. */
	let message = $state<string>();
	function edit(link?: OscLink, itsMessage?: string) {
		edited = link;
		message = itsMessage;
		editing = true;
	}

	/** As the settings of LedFx's effects are called: color_shift is Color shift. */
	const inWords = (setting: string) =>
		setting.charAt(0).toUpperCase() + setting.slice(1).replaceAll('_', ' ');
	function labelOfSlider({ light, slider }: OscLink): string {
		const { setting: key, effect } = slider!;
		const setting = inWords(key);
		const name = light === null ? undefined : ledfx.virtual(light)?.name;
		const ofOne = () =>
			name === undefined
				? m.osc_links_slider_gone({ setting })
				: m.osc_links_slider({ setting, name });
		const moves = light === null ? m.osc_links_all_slider({ setting }) : ofOne();
		if (effect === null) return moves;
		return m.osc_links_slider_only_with({ moves, effect: ledfx.effectName(effect) });
	}
	const nameOf = ({ does, scene, playlist, venue, light }: OscDraft): string | undefined => {
		if (does === 'scene') return scene && ledfx.scene(scene)?.name;
		if (does === 'playlist') return playlist && ledfx.playlist(playlist)?.name;
		if (does === 'pad') return venue && ledfx.venue(venue)?.name;
		if (does === 'brightness' && light) return ledfx.virtual(light)?.name;
	};
	function labelOf(link: OscLink): string {
		const name = nameOf(link);
		const pad = (link.pad ?? 0) + 1;
		switch (link.does!) {
			case 'scene':
				return name === undefined ? m.osc_links_start_gone_scene() : m.osc_links_start({ name });
			case 'playlist':
				return name === undefined ? m.osc_links_start_gone_playlist() : m.osc_links_start({ name });
			case 'next':
				return m.osc_links_next();
			case 'stop':
				return m.osc_links_stop();
			case 'off':
				return m.osc_links_off();
			case 'pad':
				return name === undefined ? m.osc_links_pad_gone({ pad }) : m.osc_links_pad({ pad, name });
			case 'slider':
				return labelOfSlider(link);
			case 'brightness':
				if (link.light === null) return m.osc_links_all_brightness();
				return name === undefined
					? m.osc_links_brightness_gone()
					: m.osc_links_brightness({ name });
		}
	}
	function didOf(link: OscLink): string {
		const name = nameOf(link);
		switch (link.does!) {
			case 'next':
				return m.osc_links_did_next();
			case 'stop':
				return m.osc_links_did_stop();
			case 'slider':
				return m.osc_links_did_slider({ name: labelOfSlider(link) });
			case 'off':
				return m.osc_links_did_off();
			case 'brightness':
				if (link.light === null) return m.osc_links_did_all_brightness();
		}
		// It did it, and was removed since.
		if (name === undefined) return labelOf(link);
		if (link.does === 'pad') return m.osc_links_did_pad({ pad: link.pad! + 1, name });
		return link.does === 'brightness'
			? m.osc_links_did_brightness({ name })
			: m.osc_links_did_start({ name });
	}
	const aboutOf = (link: OscLink) => ({
		label: labelOf(link),
		summary:
			link.does === 'brightness'
				? m.osc_links_range({
						message: link.message,
						from: numberAsSent(link.atBottom),
						to: numberAsSent(link.atTop)
					})
				: link.message,
		isLiteral: link.does !== 'brightness',
		isOn: link.active
	});

	/** What came of a message. LedFx can tell of it before the page has read its link. */
	function outcomeOf({ value, outcome, why, link: id }: OscHeard) {
		const link = links?.find((link) => link.id === id);
		const neutral = (text: string) => ({ tone: 'neutral' as const, text });
		if (outcome === 'failed') return { tone: 'bad' as const, text: why ?? '' };
		if (outcome === 'not_set_up' || !link) return neutral(m.osc_links_not_set_up());
		if (outcome === 'switched_off')
			return neutral(m.osc_links_switched_off({ name: labelOf(link) }));
		if (outcome === 'not_now') return neutral(why ?? m.osc_links_not_now());
		if (outcome === 'done') return { tone: 'good' as const, text: didOf(link) };
		const isStuck = link.does === 'brightness' && value === null;
		return neutral(isStuck ? m.osc_links_no_number() : m.osc_links_ready());
	}

	/** One of the two ports can be taken, and the other goes on. */
	const closed = $derived.by(() => {
		if (!live || !isListening) return;
		if (live.ports.TCP) return { protocol: 'TCP', other: 'UDP', why: live.ports.TCP };
		if (live.ports.UDP) return { protocol: 'UDP', other: 'TCP', why: live.ports.UDP };
	});
	const counts = $derived([
		...(live?.leftOut ? [m.osc_links_left_out({ count: live.leftOut })] : []),
		...(live?.unreadable ? [m.osc_links_unreadable({ count: live.unreadable })] : [])
	]);
</script>

{#if live}
	<ByItself
		when={closed !== undefined}
		says={closed && m.osc_links_no_port({ protocol: closed.protocol })}
		isBad
	>
		{#if closed}
			<TroubleBox aria-labelledby="{uid}-port" class="mb-6 grid gap-2">
				<h3 id="{uid}-port" class="font-medium">
					{m.osc_links_no_port({ protocol: closed.protocol })}
				</h3>
				<p>{withStop(closed.why)}</p>
				<p class="text-muted-foreground">
					{m.osc_links_no_port_about({ protocol: closed.protocol, other: closed.other })}
				</p>
			</TroubleBox>
		{/if}
	</ByItself>
	<ByItself when={live.isTcpWithoutFrames} says={m.osc_links_no_frames()} isBad>
		<TroubleBox aria-labelledby="{uid}-frames" class="mb-6 grid gap-2">
			<h3 id="{uid}-frames" class="font-medium">{m.osc_links_no_frames()}</h3>
			<p>{m.osc_links_no_frames_about()}</p>
		</TroubleBox>
	</ByItself>
{/if}
<div class="panel">
	<!-- Always as high, whatever comes in, so that no message moves the switches below. -->
	<div class="@container border-b">
		<div
			class="flex h-44 flex-col justify-center gap-3 overflow-hidden p-4 md:px-5 @lg:h-20 @lg:flex-row @lg:items-center @lg:justify-between"
		>
			{#if !isListening}
				<StatusText tone="neutral" text={m.osc_links_not_listening()} />
			{:else if last}
				<div class="grid min-w-0 gap-1 @lg:flex-1">
					<StatusText {...outcomeOf(last)} />
					<p class="pl-4 text-sm text-muted-foreground @lg:flex @lg:gap-3">
						<span class="block shrink-0 tabular-nums">
							{m.osc_links_last({ time: timeOfDay(new Date(last.at)) })}
						</span>
						<span class="flex h-5 min-w-0 items-center gap-3">
							<code translate="no" title={last.message} class="truncate text-foreground">
								{last.message}
							</code>
							{#if last.value !== null}
								<span class="shrink-0 tabular-nums">{numberAsSent(last.value)}</span>
							{/if}
						</span>
					</p>
				</div>
				{#if last.outcome === 'not_set_up'}
					<Button
						variant="outline"
						class="self-start @lg:self-center"
						onclick={() => edit(undefined, last.message)}
					>
						{m.osc_links_add_message()}
					</Button>
				{/if}
			{:else}
				<StatusText
					tone="neutral"
					text={m.osc_links_silent({ port: String(integration.config.port) })}
				/>
			{/if}
		</div>
	</div>
	<ErrorText message={reading.problem} class="p-4" />
	<LinkList
		{links}
		failed={reading.problem !== undefined}
		about={aboutOf}
		empty={m.osc_links_empty()}
		turn={(link, active) => reading.change(ledfx.api.setOscLinkActive(link.id, active))}
		{edit}
		remove={(link) => reading.change(ledfx.api.removeOscLink(link.id))}
		removeAbout={m.osc_links_remove_about()}
		beside={counts.length > 0 ? missed : undefined}
	/>
</div>
{#snippet missed()}
	<p class="text-sm text-muted-foreground">{counts.join(' ')}</p>
{/snippet}
<OscLinkDialog
	bind:open={editing}
	link={edited}
	{message}
	heard={live?.messages}
	{isListening}
	takenBy={(draft) => {
		const other = links?.find(
			(link) => link.message === draft.message && link.id !== edited?.id && isInTheWay(draft, link)
		);
		return other && labelOf(other);
	}}
	save={(link) => reading.change(ledfx.api.saveOscLink({ ...link, id: edited?.id }))}
/>
