<!-- The pads of a venue: press one to color its lights, or change what they are. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Venue } from '$lib/api/types';
	import { parseFields } from '$lib/schema/fields';
	import { isGradient } from '$lib/schema/gradient';
	import { Draft } from '$lib/state/draft.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { PadPresses } from '$lib/state/pad-presses';
	import ErrorText from './error-text.svelte';
	import PadGrid from './pad-grid.svelte';
	import PadsNotShown from './pads-not-shown.svelte';
	import { cssOf } from './schema-form/palette';
	import SchemaForm from './schema-form/schema-form.svelte';
	import Switcher from './switcher.svelte';

	let { venue }: { venue: Venue } = $props();
	const ledfx = useLedFx();
	const presses = new PadPresses(ledfx, () => venue);

	const fieldFor = (format: string, title: string) =>
		parseFields({ properties: { pad: { type: 'string', format, title } } });
	const FIELDS = {
		color: fieldFor('color', m.venue_pads_color()),
		gradient: fieldFor('gradient', m.venue_pads_gradient())
	};
	const MODES = [
		{ key: 'use', label: m.venue_pads_use() },
		{ key: 'change', label: m.action_change() }
	] as const;
	const KINDS = [
		{ key: 'color', label: m.venue_pads_one_color() },
		{ key: 'gradient', label: m.venue_pads_kind_gradient() }
	] as const;

	let mode = $state<(typeof MODES)[number]['key']>('use');
	let selected = $state(0);

	/** How many were in a row at the last change: with more or fewer, the same number is another pad. */
	let columns: number;
	/** Of each pad by itself. */
	const draft = new Draft(async (changes) => {
		if (columns === venue.columns)
			await ledfx.api.changePads(venue.id, changes as Record<string, string>);
	});
	const pads = $derived.by(() => {
		const edited = draft.over({});
		return venue.pads.map((pad, at) => (edited[at] as string | undefined) ?? pad);
	});
	/** The grid may have become smaller. */
	const place = $derived(Math.min(selected, pads.length - 1));
	const pad = $derived(pads[place]!);

	/** What to choose from. It follows the pad, until someone wants the other. */
	let wanted = $state<{ place: number; kind: (typeof KINDS)[number]['key'] }>();
	const kind = $derived(
		wanted?.place === place ? wanted.kind : isGradient(pad) ? 'gradient' : 'color'
	);

	/** A pad holds a color itself, not the id of a saved one. */
	const plain = (value: unknown) =>
		cssOf(value, [...ledfx.palette.colors, ...ledfx.palette.gradients]);

	function press(i: number) {
		if (mode === 'change') selected = i;
		else presses.toggle(i);
	}
</script>

<div class="grid gap-4 panel p-4 md:p-5">
	<div class="flex flex-wrap items-center justify-between gap-3">
		<Switcher bind:value={mode} label={m.venue_pads_mode()} options={MODES} />
		{#if mode === 'use' && presses.pressed !== null}
			<p class="text-sm text-muted-foreground">{m.venue_pads_release()}</p>
		{/if}
	</div>
	<PadGrid
		grid={{ ...venue, pads }}
		pressed={mode === 'change' ? place : presses.pressed}
		onpress={press}
	/>
	<PadsNotShown {venue} />
	{#if mode === 'change'}
		<section class="grid gap-3 border-t pt-4" aria-label={m.shared_pad({ number: place + 1 })}>
			<div class="flex flex-wrap items-center justify-between gap-3">
				<h3 class="text-sm font-medium">{m.shared_pad({ number: place + 1 })}</h3>
				<Switcher
					bind:value={() => kind, (next) => (wanted = { place, kind: next })}
					label={m.venue_pads_kind()}
					options={KINDS}
				/>
			</div>
			<SchemaForm
				fields={FIELDS[kind]}
				values={{ pad }}
				onchange={(_, value) => {
					columns = venue.columns;
					void draft.set(String(place), plain(value));
				}}
			/>
			<ErrorText message={draft.errors[place]} over={draft.past[place]} />
		</section>
	{/if}
</div>
