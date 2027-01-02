<!-- What a button or a fader does. Using it fills in its message, and the range of a fader. -->
<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { untrack } from 'svelte';
	import type { OscDraft, OscHeard } from '$lib/api/types';
	import { NEW_OSC_DRAFT } from '$lib/api/v2/osc';
	import { Button } from '$lib/components/ui/button';
	import { Input } from '$lib/components/ui/input';
	import { Label } from '$lib/components/ui/label';
	import { Finder, rangeOf, shareOf, type OscDoes } from '$lib/osc';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { numberAsSent, optionsByName } from '$lib/text';
	import ConfirmDialog from './confirm-dialog.svelte';
	import ErrorText from './error-text.svelte';
	import PadGrid from './pad-grid.svelte';
	import RadioRow from './radio-row.svelte';
	import NumberInput from './schema-form/number-input.svelte';
	import OptionControl from './schema-form/option-control.svelte';
	import Switcher from './switcher.svelte';

	interface Props {
		open: boolean;
		/** Without one it is new. */
		link?: OscDraft;
		/** Of a new one, when it is known already. */
		message?: string;
		/** What LedFx heard, newest first. Not there until it has told. */
		heard: OscHeard[] | undefined;
		isListening: boolean;
		/** What else has its message, and can't be beside it. */
		takenBy: (link: OscDraft) => string | undefined;
		save: (link: OscDraft) => Promise<void>;
	}
	let {
		open = $bindable(),
		link,
		message = '',
		heard,
		isListening,
		takenBy,
		save
	}: Props = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	const DOES: { value: OscDoes; label: string }[] = [
		{ value: 'scene', label: m.osc_link_dialog_does_scene() },
		{ value: 'playlist', label: m.osc_link_dialog_does_playlist() },
		{ value: 'next', label: m.osc_link_dialog_does_next() },
		{ value: 'stop', label: m.osc_link_dialog_does_stop() },
		{ value: 'off', label: m.osc_link_dialog_does_off() },
		{ value: 'brightness', label: m.osc_link_dialog_does_brightness() },
		{ value: 'pad', label: m.osc_link_dialog_does_pad() }
	];

	const ABOUT_PRESS = {
		off: {
			switch: m.osc_link_dialog_switch_off_about,
			follow: m.osc_link_dialog_follow_off_about
		},
		pad: { switch: m.osc_link_dialog_switch_pad_about, follow: m.osc_link_dialog_follow_pad_about }
	};

	let changes = $state.raw<Partial<OscDraft>>({});
	/** The lowest and the highest that its fader sent since this is open. */
	let sent = $state.raw<{ low: number; high: number }>();
	const stored = $derived<OscDraft>(link ?? { ...NEW_OSC_DRAFT, message });
	/** The range of one that is stored stays as somebody set it. */
	const learnsRange = $derived(!link || (changes.message ?? link.message) !== link.message);
	const now = $derived<OscDraft>({
		...stored,
		...(learnsRange && sent ? rangeOf(sent.low, sent.high) : {}),
		...changes
	});
	const set = (some: Partial<OscDraft>) => (changes = { ...changes, ...some });

	let finder = new Finder();
	/** Somebody used it while this was open. */
	let isFound = $state(false);
	let byThemselves = $state.raw<string[]>([]);
	function listen(heard: readonly OscHeard[]) {
		const used = finder.used(heard);
		byThemselves = finder.byThemselves;
		if (now.message === '' && used !== undefined) {
			choose(used);
			isFound = true;
		}
		const value = heard.find(({ message }) => message === now.message)?.value;
		if (typeof value !== 'number') return;
		sent = { low: Math.min(sent?.low ?? value, value), high: Math.max(sent?.high ?? value, value) };
	}
	// As long as this is open. What was heard before doesn't count.
	$effect(() => {
		if (open && heard) untrack(() => listen(heard));
	});
	function choose(message: string) {
		set({ message });
		sent = undefined;
		isFound = false;
	}
	function startOver() {
		choose('');
		finder = new Finder();
		if (heard) listen(heard);
	}

	const last = $derived(heard?.find(({ message }) => message === now.message));
	const status = $derived.by(() => {
		if (now.message === '')
			return isListening ? m.osc_link_dialog_use() : m.osc_link_dialog_not_listening();
		if (!last) return m.osc_link_dialog_try();
		if (last.value === null) return isFound ? m.osc_link_dialog_found() : m.osc_link_dialog_try();
		const value = numberAsSent(last.value);
		if (now.does === 'brightness' && now.atBottom !== now.atTop)
			return m.osc_link_dialog_sends({
				value,
				percent: Math.round(shareOf(last.value, now) * 100)
			});
		if (!isFound) return m.osc_link_dialog_sent({ value });
		// A 0 is a button that somebody let go of by now.
		return last.value === 0 ? m.osc_link_dialog_found() : m.osc_link_dialog_found_value({ value });
	});
	const takenName = $derived(
		now.message === '' ? undefined : takenBy({ ...now, message: now.message.trim() })
	);
	const venue = $derived(now.venue && ledfx.venue(now.venue));

	/** It was for something that has been removed since. */
	const gone = $derived.by(() => {
		if (now.does === 'scene' && now.scene && !ledfx.scene(now.scene))
			return m.osc_link_dialog_scene_gone();
		if (now.does === 'playlist' && now.playlist && !ledfx.playlist(now.playlist))
			return m.osc_link_dialog_playlist_gone();
		if (now.does === 'pad' && now.venue && !venue) return m.dmx_link_dialog_venue_gone();
		if (now.does === 'pad' && venue && now.pad !== undefined && now.pad >= venue.pads.length)
			return m.dmx_link_dialog_pads({ name: venue.name, count: venue.pads.length });
		if (now.does === 'brightness' && now.light && !ledfx.virtual(now.light))
			return m.dmx_link_dialog_light_gone();
	});
	const isChosen = $derived.by(() => {
		if (now.does === undefined || gone !== undefined) return false;
		if (now.does === 'scene') return now.scene !== undefined;
		if (now.does === 'playlist') return now.playlist !== undefined;
		if (now.does === 'pad') return venue !== undefined && now.pad !== undefined;
		return now.does !== 'brightness' || now.atBottom !== now.atTop;
	});
</script>

<ConfirmDialog
	bind:open
	title={link ? m.osc_link_dialog_title_change() : m.osc_link_dialog_title_add()}
	description={m.osc_link_dialog_about()}
	saves
	canConfirm={now.message.trim() !== '' && takenName === undefined && isChosen}
	confirm={() => save({ ...now, message: now.message.trim() })}
	onclosed={() => {
		changes = {};
		sent = undefined;
		isFound = false;
		byThemselves = [];
		finder = new Finder();
	}}
>
	<div class="grid min-w-0 gap-3">
		<p role="status" class="rounded-lg bg-accent px-3 py-2 text-sm tabular-nums">{status}</p>
		<div class="grid gap-2">
			<Label for="{uid}-message">{m.osc_link_dialog_message()}</Label>
			<div class="flex gap-2">
				<Input
					id="{uid}-message"
					value={now.message}
					placeholder="/…"
					translate="no"
					autocapitalize="off"
					autocomplete="off"
					spellcheck="false"
					class="min-w-0 flex-1 font-mono text-sm"
					oninput={({ currentTarget }) => choose(currentTarget.value)}
				/>
				{#if now.message !== ''}
					<Button variant="outline" onclick={startOver}>{m.osc_link_dialog_use_another()}</Button>
				{/if}
			</div>
			<ErrorText
				message={takenName === undefined ? undefined : m.osc_link_dialog_taken({ name: takenName })}
			/>
		</div>
		{#if now.message === '' && byThemselves.length > 0}
			<div class="grid gap-2">
				<p id="{uid}-others" class="text-sm text-muted-foreground">{m.osc_link_dialog_others()}</p>
				<ul
					aria-labelledby="{uid}-others"
					class="max-h-36 divide-y overflow-y-auto rounded-lg border"
				>
					{#each byThemselves as message (message)}
						<li class="flex">
							<RadioRow
								name="{uid}-others"
								label={message}
								checked={false}
								choose={() => choose(message)}
							>
								{@const value = heard?.find((each) => each.message === message)?.value}
								{#if typeof value === 'number'}
									<span class="text-muted-foreground tabular-nums">{numberAsSent(value)}</span>
								{/if}
							</RadioRow>
						</li>
					{/each}
				</ul>
			</div>
		{/if}
	</div>
	<div class="grid gap-2">
		<Label for="{uid}-does">{m.osc_link_dialog_does()}</Label>
		<OptionControl
			id="{uid}-does"
			placeholder={m.osc_link_dialog_choose_does()}
			options={DOES}
			value={now.does}
			onchange={(does) => set({ does: does as OscDoes })}
		/>
	</div>
	{#if now.does === 'scene'}
		{@render oneOf(
			m.osc_link_dialog_scene(),
			m.osc_link_dialog_choose_scene(),
			ledfx.scenes,
			now.scene,
			(scene) => set({ scene }),
			m.osc_link_dialog_no_scenes
		)}
	{:else if now.does === 'playlist'}
		{@render oneOf(
			m.osc_link_dialog_playlist(),
			m.osc_link_dialog_choose_playlist(),
			ledfx.playlists,
			now.playlist,
			(playlist) => set({ playlist }),
			m.osc_link_dialog_no_playlists
		)}
	{:else if now.does === 'pad'}
		{@render oneOf(
			m.dmx_link_dialog_venue(),
			m.dmx_link_dialog_choose_venue(),
			ledfx.venues,
			now.venue,
			(venue) => set({ venue, pad: undefined }),
			m.dmx_link_dialog_no_venues
		)}
		{#if venue}
			<PadGrid grid={venue} pressed={now.pad} onpress={(pad) => set({ pad })} size="3rem" />
		{/if}
	{:else if now.does === 'brightness'}
		<div class="grid gap-2">
			<Label for="{uid}-light">{m.shared_lights()}</Label>
			<OptionControl
				id="{uid}-light"
				options={[{ value: null, label: m.shared_all_lights() }, ...optionsByName(ledfx.virtuals)]}
				value={now.light}
				onchange={(light) => set({ light: light as OscDraft['light'] })}
			/>
		</div>
		<div class="grid gap-2">
			<div class="grid grid-cols-2 gap-3">
				{@render number(m.osc_link_dialog_dark_at(), now.atBottom, (atBottom) =>
					set({ atBottom, atTop: now.atTop })
				)}
				{@render number(m.osc_link_dialog_full_at(), now.atTop, (atTop) =>
					set({ atTop, atBottom: now.atBottom })
				)}
			</div>
			{#if now.atBottom === now.atTop}
				<ErrorText message={m.osc_link_dialog_range_same()} />
			{:else if learnsRange && changes.atBottom === undefined}
				<p class="text-sm text-muted-foreground">{m.osc_link_dialog_range_about()}</p>
			{/if}
		</div>
	{/if}
	<ErrorText message={gone} />
	{#if now.does === 'off' || now.does === 'pad'}
		<div class="grid gap-2">
			<Switcher
				label={m.osc_link_dialog_when_pressed()}
				bind:value={() => now.whenPressed, (whenPressed) => set({ whenPressed })}
				options={[
					{ key: 'switch', label: m.osc_link_dialog_switch() },
					{ key: 'follow', label: m.osc_link_dialog_follow() }
				]}
			/>
			<p class="text-sm text-muted-foreground">{ABOUT_PRESS[now.does][now.whenPressed]()}</p>
		</div>
	{/if}
</ConfirmDialog>

{#snippet oneOf<Id extends string>(
	label: string,
	placeholder: string,
	items: readonly { id: Id; name: string }[],
	value: Id | undefined,
	onchange: (value: Id) => void,
	none: typeof m.osc_link_dialog_no_scenes
)}
	<div class="grid gap-2">
		<Label for="{uid}-one">{label}</Label>
		{#if items.length > 0}
			<OptionControl
				id="{uid}-one"
				{placeholder}
				options={optionsByName(items)}
				{value}
				onchange={(value) => onchange(value as Id)}
			/>
		{:else}
			<p class="text-sm text-muted-foreground">
				<ParaglideMessage message={none}>
					{#snippet link({ children })}
						<a href={href({ name: now.does === 'pad' ? 'venues' : 'scenes' })} class="text-link">
							{@render children?.()}
						</a>
					{/snippet}
				</ParaglideMessage>
			</p>
		{/if}
	</div>
{/snippet}
{#snippet number(label: string, value: number, onchange: (value: number) => void)}
	<Label class="grid gap-1.5 font-normal">
		{label}
		<NumberInput {value} onchange={(next) => onchange(next!)} />
	</Label>
{/snippet}
