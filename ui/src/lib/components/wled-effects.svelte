<!-- The effects that a WLED draws itself, to choose another for one of its segments. -->
<script lang="ts">
	import CheckIcon from '@lucide/svelte/icons/check';
	import { tick } from 'svelte';
	import type { DeviceId, IntegrationId } from '$lib/api/types';
	import type { WledEffect, WledEffects } from '$lib/api/v2/wled-effects';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import { isFound } from '$lib/text';
	import ErrorText from './error-text.svelte';
	import FilterChips from './filter-chips.svelte';
	import NoMatch from './no-match.svelte';
	import OptionControl from './schema-form/option-control.svelte';
	import SearchField from './search-field.svelte';

	interface Props {
		device: DeviceId;
		/** The integration that sends the sound to it. */
		from: IntegrationId;
		/** LedFx lights it. */
		isLit: boolean;
	}
	let { device, from, isLit }: Props = $props();
	const ledfx = useLedFx();
	const uid = $props.id();

	let wled = $state.raw<WledEffects>();
	let picked = $state<number>();
	const segments = $derived(wled?.segments ?? []);
	const segment = $derived(
		segments.find(({ id }) => id === picked) ?? segments.find(({ isOn }) => isOn) ?? segments[0]
	);
	const now = $derived(wled?.effects.find(({ id }) => id === segment?.effect));

	let list = $state<HTMLElement>();
	const submission = new Submission();
	const read = () =>
		submission.run(async () => {
			wled = await ledfx.api.wledEffects(from, device);
			await tick();
			list?.querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: 'nearest' });
		});
	void read();

	let starting = $state<number>();
	async function choose(id: number) {
		if (starting !== undefined || !segment) return;
		const { id: at } = segment;
		starting = id;
		const isDone = await submission.run(async () => {
			wled = await ledfx.api.chooseWledEffect(from, device, at, id);
		});
		// The WLED can have it all the same, when only its answer was lost.
		if (!isDone) wled = await ledfx.api.wledEffects(from, device).catch(() => wled);
		starting = undefined;
	}

	const FOLLOWING = m.wled_effects_follows();
	/** They are what the sound is for. */
	let only = $state<string | undefined>(FOLLOWING);
	let search = $state('');
	let field = $state<SearchField>();
	function showAll() {
		search = '';
		only = undefined;
		field?.focus();
	}
	const fitting = $derived(
		(wled?.effects ?? []).filter(({ needsMatrix }) => segment?.isMatrix || !needsMatrix)
	);
	const canFollow = $derived(fitting.some(({ follows }) => follows.length > 0));
	const shown = $derived(
		fitting.filter(
			({ name, follows }) =>
				isFound(search, name) && (!canFollow || only !== FOLLOWING || follows.length > 0)
		)
	);
	const followed = ({ follows }: WledEffect) => {
		if (follows.length > 1) return m.wled_effects_both();
		if (follows[0] === 'volume') return m.wled_effects_volume();
		if (follows[0] === 'frequencies') return m.wled_effects_frequencies();
	};
</script>

{#if wled && segment}
	<div class="grid gap-3 text-sm">
		{#if isLit}
			<p>{m.wled_effects_lit()}</p>
		{:else if !wled.isOn || !segment.isOn}
			<p>{m.wled_effects_off()}</p>
		{/if}
		{#if wled.runsPlaylist}<p>{m.wled_effects_playlist()}</p>{/if}
		{#if segments.length > 1}
			<div class="grid gap-1.5">
				<span class="font-medium" aria-hidden="true">{m.wled_effects_segment()}</span>
				<OptionControl
					id="{uid}-segment"
					aria-label={m.wled_effects_segment()}
					options={segments.map(({ id, name }) => ({
						value: id,
						label: name ?? m.wled_effects_segment_number({ number: id })
					}))}
					value={segment.id}
					onchange={(id) => (picked = id as number)}
				/>
			</div>
		{/if}
		<p role="status">
			{now ? m.wled_effects_now({ effect: now.name }) : m.wled_effects_now_unknown()}
		</p>
		<SearchField
			bind:this={field}
			bind:value={search}
			label={m.effect_picker_search()}
			placeholder={m.effect_picker_search_all({ count: fitting.length })}
		/>
		{#if canFollow}
			<FilterChips label={m.wled_effects_show()} options={[FOLLOWING]} bind:value={only} />
		{/if}
	</div>
	<ErrorText message={submission.problem} over={submission.over} />
	<ul
		bind:this={list}
		class="-mx-2 min-h-32 flex-1 overflow-y-auto"
		aria-label={m.wled_effects_list()}
	>
		{#each shown as effect (effect.id)}
			<li>
				<button
					type="button"
					aria-pressed={effect.id === segment.effect}
					class={[
						'flex min-h-10 w-full items-center gap-3 rounded-md px-2 text-left text-sm hover:bg-accent aria-pressed:bg-accent md:min-h-9',
						effect.id === starting && 'motion-safe:animate-pulse'
					]}
					onclick={() => choose(effect.id)}
				>
					<span class="min-w-0 flex-1 truncate" translate="no">{effect.name}</span>
					{#if effect.follows.length > 0}
						<span class="text-muted-foreground">{followed(effect)}</span>
					{/if}
					<CheckIcon
						class={['size-4 shrink-0', effect.id !== segment.effect && 'invisible']}
						aria-hidden="true"
					/>
				</button>
			</li>
		{:else}
			<li class="p-2">
				<NoMatch text={m.effect_picker_none({ search })} {showAll} />
			</li>
		{/each}
	</ul>
{:else if submission.busy}
	<p class="text-sm text-muted-foreground" role="status">{m.wled_effects_asking()}</p>
{:else}
	<ErrorText message={submission.problem} over={submission.over} />
	<Button variant="outline" class="justify-self-start" onclick={read}>
		{m.action_try_again()}
	</Button>
{/if}
