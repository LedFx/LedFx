<!-- What a button or some faders of a desk do. Moving them fills in their channels. -->
<script module lang="ts">
	import type { DmxAction } from '$lib/dmx';
	import { m } from '$lib/paraglide/messages.js';

	const ACTIONS: {
		key: DmxAction;
		label: () => string;
		about: () => string;
		/** What to do on the desk, so that its numbers fill in. */
		move: () => string;
	}[] = [
		{
			key: 'press',
			label: m.dmx_link_dialog_press,
			about: m.dmx_link_dialog_press_about,
			move: m.dmx_link_dialog_press_move
		},
		{
			key: 'color',
			label: m.dmx_link_dialog_color,
			about: m.dmx_link_dialog_color_about,
			move: m.dmx_link_dialog_color_move
		},
		{
			key: 'wash',
			label: m.dmx_link_dialog_wash,
			about: m.dmx_link_dialog_wash_about,
			move: m.dmx_link_dialog_wash_move
		}
	];
</script>

<script lang="ts">
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { ApiError } from '$lib/api/errors';
	import type { DmxDraft, DmxTarget, IntegrationId } from '$lib/api/types';
	import { href } from '$lib/router.svelte';
	import { Label } from '$lib/components/ui/label';
	import { atRest, CHANNELS, channelsFrom, moved, PARTS, type DmxValues } from '$lib/dmx';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';
	import ConfirmDialog from './confirm-dialog.svelte';
	import ErrorText from './error-text.svelte';
	import PadGrid from './pad-grid.svelte';
	import NumberInput from './schema-form/number-input.svelte';
	import OptionControl from './schema-form/option-control.svelte';
	import Switcher from './switcher.svelte';

	interface Props {
		open: boolean;
		integration: IntegrationId;
		/** Without one it is new. */
		link?: DmxDraft;
		save: (link: DmxDraft) => Promise<void>;
	}
	let { open = $bindable(), integration, link, save }: Props = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	const NEW: DmxDraft = { does: 'press', active: true, universe: 0, channels: [1] };
	let changes = $state.raw<Partial<DmxDraft>>({});
	const now = $derived<DmxDraft>({ ...NEW, ...link, ...changes });
	/** What LedFx refused of what is here now. What somebody changes is no longer it. */
	let refused = $state.raw<Readonly<Record<string, string>>>({});
	const isRefused = (...names: string[]) => names.some((name) => name in refused);
	function set(some: Partial<DmxDraft>) {
		changes = { ...changes, ...some };
		refused = {};
	}
	async function confirm() {
		try {
			await save(now);
		} catch (error) {
			if (!(error instanceof ApiError) || Object.keys(error.fields).length === 0) throw error;
			refused = error.fields;
			throw new Error(m.dmx_link_dialog_not_taken(), { cause: error });
		}
	}
	const action = $derived(ACTIONS.find(({ key }) => key === now.does)!);

	/** A helper of a Blender only if the link has it already. */
	const offered = $derived(
		ledfx.virtuals.filter(({ id, blender_helper }) => !blender_helper || id === link?.target?.id)
	);
	const targets = $derived<{ label: string; value: DmxTarget }[]>([
		...ledfx.venues.toSorted(byName).map(({ id, name }) => ({
			label: now.does === 'press' ? name : m.dmx_link_dialog_venue_target({ name }),
			value: { kind: 'venue' as const, id }
		})),
		...(now.does === 'press' ? [] : offered.toSorted(byName)).map(({ id, name }) => ({
			label: name,
			value: { kind: 'light' as const, id }
		}))
	]);
	/** The same object as its option has: a select compares them. */
	const target = $derived(targets.find(({ value }) => value.id === now.target?.id)?.value);
	const venue = $derived(target?.kind === 'venue' ? ledfx.venue(target.id) : undefined);

	// An old link can hold what LedFx no longer takes: the reason stands at what has to change.
	const targetProblem = $derived.by(() => {
		const { kind, id } = now.target ?? {};
		if (kind === 'venue' && (!ledfx.venue(id!) || isRefused('pad_set_id')))
			return m.dmx_link_dialog_venue_gone();
		if (kind === 'light' && (!ledfx.virtual(id!) || isRefused('virtual_id')))
			return m.dmx_link_dialog_light_gone();
	});
	const padProblem = $derived.by(() => {
		if (now.does !== 'press') return;
		if (now.pad !== undefined && !now.target) return m.dmx_link_dialog_pad_needs_venue();
		if (venue && now.pad !== undefined && (now.pad >= venue.pads.length || isRefused('pad_index')))
			return m.dmx_link_dialog_pads({ name: venue.name, count: venue.pads.length });
	});
	const numberProblem = $derived(
		isRefused('channels', 'universe') ? m.dmx_link_dialog_numbers_refused() : undefined
	);

	const isChannel = (channel: number) => channel >= 1 && channel <= CHANNELS;
	const isComplete = $derived(
		target !== undefined &&
			now.channels.every(isChannel) &&
			(now.does !== 'press' || (now.pad !== undefined && now.pad < (venue?.pads.length ?? 0)))
	);

	let found = $state(false);
	let isSilent = $state(false);
	// Listens to the desk as long as the dialog is open.
	$effect(() => {
		if (!open) return;
		let rest: DmxValues = {};
		/** As long as the same fader is up, what somebody types counts. */
		let last = '';
		return ledfx.onDmx(integration, (values) => {
			isSilent = Object.keys(values).length === 0;
			const { universe, channel } = moved(rest, values) ?? {};
			const place = `${universe} ${channel}`;
			if (universe !== undefined && channel !== undefined && place !== last) {
				last = place;
				found = true;
				set({ universe, channels: channelsFrom(channel, now.does) });
			}
			rest = atRest(rest, values);
		});
	});
</script>

<ConfirmDialog
	bind:open
	title={link ? m.dmx_link_dialog_title_change() : m.dmx_link_dialog_title_add()}
	description={m.dmx_link_dialog_about()}
	saves
	canConfirm={isComplete}
	{confirm}
	onclosed={() => {
		changes = {};
		refused = {};
		found = false;
	}}
>
	<div class="grid gap-2">
		<Switcher
			bind:value={
				() => now.does, (does) => set({ does, channels: channelsFrom(now.channels[0] ?? 1, does) })
			}
			label={m.dmx_link_dialog_does()}
			options={ACTIONS.map(({ key, label }) => ({ key, label: label() }))}
		/>
		<p class="text-sm text-muted-foreground">{action.about()}</p>
	</div>
	<div class="grid gap-2">
		<Label for="{uid}-target">
			{now.does === 'press' ? m.dmx_link_dialog_venue() : m.shared_lights()}
		</Label>
		{#if targets.length > 0}
			<OptionControl
				id="{uid}-target"
				placeholder={now.does === 'press'
					? m.dmx_link_dialog_choose_venue()
					: m.dmx_link_dialog_choose_target()}
				options={targets}
				value={target}
				onchange={(value) => set({ target: value as DmxTarget, pad: undefined })}
			/>
		{:else}
			<p class="text-sm text-muted-foreground">
				<ParaglideMessage message={m.dmx_link_dialog_no_venues}>
					{#snippet link({ children })}
						<a href={href({ name: 'venues' })} class="text-link">{@render children?.()}</a>
					{/snippet}
				</ParaglideMessage>
			</p>
		{/if}
		{#if now.does === 'press' && venue}
			<PadGrid grid={venue} pressed={now.pad} onpress={(pad) => set({ pad })} size="3rem" />
		{/if}
		<ErrorText message={targetProblem} />
		<ErrorText message={padProblem} />
	</div>
	<fieldset class="grid min-w-0 gap-3">
		<legend class="mb-2 text-sm font-medium">{m.dmx_link_dialog_on_desk()}</legend>
		<p role="status" class="rounded-lg bg-accent px-3 py-2 text-sm">
			{#if isSilent}
				{m.dmx_link_dialog_silent()}
			{:else if found}
				{m.dmx_link_dialog_found()}
				{#if now.channels.length > 1}{m.dmx_link_dialog_found_others()}{/if}
			{:else}
				{action.move()}
			{/if}
		</p>
		<div class="grid grid-cols-[repeat(auto-fit,minmax(5rem,1fr))] gap-3">
			{#each PARTS[now.does] as part, i (part)}
				{@render number(part(), now.channels[i], 1, CHANNELS, (value) =>
					set({ channels: now.channels.with(i, value) })
				)}
			{/each}
			{@render number(m.dmx_link_dialog_universe(), now.universe, 0, 0x7fff, (universe) =>
				set({ universe })
			)}
		</div>
		<ErrorText message={numberProblem} />
	</fieldset>
</ConfirmDialog>

{#snippet number(
	label: string,
	value: number | undefined,
	min: number,
	max: number,
	onchange: (value: number) => void
)}
	<Label class="grid gap-1.5 font-normal">
		{label}
		<NumberInput {value} {min} {max} step={1} keeps onchange={(next) => onchange(next!)} />
	</Label>
{/snippet}
