<!-- One thing that LedFx does with the track that plays: a switch, and below it how. -->
<script lang="ts" generics="Use extends keyof NowPlayingUses">
	import { m } from '$lib/paraglide/messages.js';
	import type { Snippet } from 'svelte';
	import type { NowPlayingUses, Virtual, VirtualId } from '$lib/api/types';
	import { Draft } from '$lib/state/draft.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName } from '$lib/text';
	import Checklist from './checklist.svelte';
	import ErrorText from './error-text.svelte';
	import QuickSwitch from './quick-switch.svelte';
	import NumberInput from './schema-form/number-input.svelte';
	import { Label } from './ui/label';

	interface Props {
		use: Use;
		title: string;
		about: string;
		/** It can be for every light. Otherwise it is only for those with rows. */
		isForAll?: boolean;
		/** More to set. */
		children?: Snippet<
			[values: NowPlayingUses[Use], set: (key: string, value: unknown) => void, uid: string]
		>;
	}
	let { use, title, about, isForAll = false, children }: Props = $props();
	const uid = $props.id();
	const ledfx = useLedFx();

	const draft = new Draft(async (changes) => {
		await ledfx.api.updateNowPlaying(use, changes as Partial<NowPlayingUses[Use]>);
	});
	const set = (key: string, value: unknown) => draft.set(key, value);
	const values = $derived(
		draft.over({ ...ledfx.nowPlaying!.uses[use] }) as unknown as NowPlayingUses[Use]
	);
	const seconds = $derived('duration_s' in values ? values.duration_s : undefined);

	/** Null: every light, also those to come. */
	const chosen = $derived<VirtualId[] | null>(values.virtual_ids);
	const hasRows = ({ config }: Virtual) => Number(config.rows) > 1;
	const lights = $derived(
		ledfx.virtuals
			.filter((light) => isForAll || hasRows(light) || chosen?.includes(light.id))
			.toSorted(byName)
	);
	const isIn = ({ id }: Virtual) => chosen === null || chosen.includes(id);

	function pick(light: Virtual, value: boolean) {
		const ids: VirtualId[] = lights
			.filter((each) => (each.id === light.id ? value : isIn(each)))
			.map(({ id }) => id);
		if (isForAll && ids.length === 0)
			set('enabled', false); // for no light at all it is off
		else set('virtual_ids', isForAll && ids.length === lights.length ? null : ids);
	}
</script>

<section aria-labelledby="{uid}-title" class="panel">
	<div class="flex items-center justify-between gap-6 p-4 md:px-5">
		<div>
			<h2 id="{uid}-title" class="font-medium">{title}</h2>
			<p id="{uid}-about" class="text-sm text-muted-foreground">{about}</p>
		</div>
		<QuickSwitch
			name={title}
			describedby="{uid}-about"
			isOn={ledfx.nowPlaying!.uses[use].enabled}
			turn={(on) =>
				ledfx.api.updateNowPlaying(use, { enabled: on } as Partial<NowPlayingUses[Use]>)}
		/>
	</div>
	{#if values.enabled}
		<div class="grid gap-4 border-t p-4 md:p-5">
			{#if lights.length > 0}
				<Checklist
					legend={isForAll ? m.shared_lights() : m.now_playing_use_lights_rows()}
					items={lights}
					{isIn}
					onpick={pick}
					noteOn={ledfx.doing}
				/>
				{#if chosen?.length === 0}
					<p class="text-sm">{m.now_playing_use_choose()}</p>
				{/if}
			{:else}
				<p class="text-sm text-muted-foreground">
					{m.now_playing_use_no_matrix()}
				</p>
			{/if}
			{@render children?.(values, set, uid)}
			{#if seconds !== undefined}
				<div class="flex items-center justify-between gap-6">
					<Label for="{uid}-seconds" class="leading-normal font-normal">
						<span>
							{m.now_playing_use_seconds()}
							<span class="block text-muted-foreground">{m.now_playing_use_seconds_zero()}</span>
						</span>
					</Label>
					<NumberInput
						id="{uid}-seconds"
						class="w-20"
						value={seconds}
						min={0}
						max={60}
						step={1}
						onchange={(value) =>
							set('duration_s', Math.min(60, Math.max(0, Math.round(value ?? 0))))}
					/>
				</div>
			{/if}
		</div>
	{/if}
	{#each Object.entries(draft.errors) as [key, message] (key)}
		<ErrorText {message} class="px-4 pb-4 md:px-5" />
	{/each}
</section>
