<!-- The pads of a venue: press one to colour its lights, or change what they are. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Venue } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { parseFields } from '$lib/schema/fields';
	import { isGradient } from '$lib/schema/gradient';
	import { attempt } from '$lib/state/attempt';
	import { Draft } from '$lib/state/draft.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { inWords } from '$lib/text';
	import ErrorText from './error-text.svelte';
	import PadGrid from './pad-grid.svelte';
	import { cssOf } from './schema-form/palette';
	import SchemaForm from './schema-form/schema-form.svelte';
	import Switcher from './switcher.svelte';

	let { venue }: { venue: Venue } = $props();
	const ledfx = useLedFx();

	const fieldFor = (format: string, title: string) =>
		parseFields({ properties: { pad: { type: 'string', format, title } } });
	const FIELDS = {
		color: fieldFor('color', m.venue_pads_colour()),
		gradient: fieldFor('gradient', m.venue_pads_gradient())
	};
	const MODES = [
		{ key: 'use', label: m.venue_pads_use() },
		{ key: 'change', label: m.action_change() }
	] as const;
	const KINDS = [
		{ key: 'color', label: m.venue_pads_one_colour() },
		{ key: 'gradient', label: m.venue_pads_kind_gradient() }
	] as const;

	let mode = $state<(typeof MODES)[number]['key']>('use');
	let selected = $state(0);

	const draft = new Draft((changes) =>
		ledfx.api.updateVenue(venue.id, { pads: changes.pads as string[] })
	);
	const pads = $derived(draft.over({ pads: venue.pads }).pads as string[]);
	/** The grid may have become smaller. */
	const place = $derived(Math.min(selected, pads.length - 1));
	const pad = $derived(pads[place]!);

	/** What to choose from. It follows the pad, until someone wants the other. */
	let wanted = $state<{ place: number; kind: (typeof KINDS)[number]['key'] }>();
	const kind = $derived(
		wanted?.place === place ? wanted.kind : isGradient(pad) ? 'gradient' : 'color'
	);

	/** A pad holds a colour itself, not the id of a saved one. */
	const plain = (value: unknown) =>
		cssOf(value, [...ledfx.palette.colors, ...ledfx.palette.gradients]);

	function press(i: number) {
		if (mode === 'change') selected = i;
		else void attempt(m.venue_pads_colour_failed(), () => ledfx.api.pressPad(venue.id, i));
	}
	const WHY_NOT = {
		switched_off: m.venue_pads_switched_off,
		pixels_in_use: m.venue_pads_in_use,
		no_pixels: m.venue_pads_no_leds,
		dmx_paused: m.venue_pads_desk_paused,
		silence: m.venue_pads_silence,
		dmx_color: m.venue_pads_desk_colour,
		draft: m.venue_pads_draft
	} satisfies Record<Venue['notShownOn'][number]['reason'], unknown>;
	/** The lights that don't show the pad that is on, by the reason. */
	const missing = $derived(
		Object.entries(Object.groupBy(venue.notShownOn, ({ reason }) => reason)).map(
			([reason, lights]) => ({
				reason: reason as keyof typeof WHY_NOT,
				count: lights.length,
				names: inWords(lights.map(({ light }) => ledfx.nameOf(light) ?? m.shared_removed_light()))
			})
		)
	);
	const release = () =>
		attempt(m.venue_pads_release_failed(), () => ledfx.api.releasePads(venue.id));
</script>

<div class="grid gap-4 panel p-4 md:p-5">
	<div class="flex flex-wrap items-center justify-between gap-3">
		<Switcher bind:value={mode} label={m.venue_pads_mode()} options={MODES} />
		<Button variant="outline" size="lg" disabled={venue.pressed === null} onclick={release}>
			{m.venue_pads_release()}
		</Button>
	</div>
	<PadGrid
		grid={{ ...venue, pads }}
		pressed={mode === 'change' ? place : venue.pressed}
		onpress={press}
	/>
	<div role="status" class="grid gap-1 text-sm text-muted-foreground empty:hidden">
		{#each missing as { reason, ...lights } (reason)}<p>{WHY_NOT[reason](lights)}</p>{/each}
	</div>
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
				onchange={(_, value) => draft.set('pads', pads.with(place, plain(value)))}
			/>
			<ErrorText message={draft.errors.pads} />
		</section>
	{/if}
</div>
