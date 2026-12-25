<!--
	Goes with a number setting. Closed it is a button, "Follow", or a sentence. Open it asks what, how
	far and how quickly.
-->
<script lang="ts">
	import ErrorText from '../error-text.svelte';
	import { tick } from 'svelte';
	import { atSpeed, SPEEDS, speedOf, timesOf, type Speed } from '$lib/builder/follow';
	import { isFollow, type Follow } from '$lib/builder/look';
	import { COMMON, type Signal } from '$lib/builder/signals';
	import NumberInput from '$lib/components/schema-form/number-input.svelte';
	import SliderControl from '$lib/components/schema-form/slider-control.svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { preferences } from '$lib/state/preferences.svelte';
	import { metersIn } from './signal-meters';
	import { followSentence } from './stack';
	import type { OnHeard } from './types';

	interface Props {
		label: string;
		/** The plain value, or the follow. */
		value: number | Follow;
		min: number;
		max: number;
		step: number;
		/** Shown as a percentage of this. */
		percentOf?: number;
		signals: readonly Signal[];
		onheard: OnHeard;
		onfollow: (follow: Follow) => void;
		onstop: () => void;
		/** Without it, no formula is offered. */
		onformula?: () => void;
		/** Why LedFx refused it. */
		error?: string;
	}
	let {
		label,
		value,
		min,
		max,
		step,
		percentOf,
		signals,
		onheard,
		onfollow,
		onstop,
		onformula,
		error
	}: Props = $props();
	const uid = $props.id();

	const SPEED_NAMES: Record<Speed, () => string> = {
		snappy: m.follow_control_snappy,
		smooth: m.follow_control_smooth,
		slow: m.follow_control_slow
	};
	const ENDS = [
		{
			end: 'from',
			words: m.follow_control_at_quiet,
			named: m.follow_control_at_quiet_label,
			numbered: m.follow_control_at_quiet_number
		},
		{
			end: 'to',
			words: m.follow_control_at_loud,
			named: m.follow_control_at_loud_label,
			numbered: m.follow_control_at_loud_number
		}
	] as const;
	const TIMES = [
		{ time: 'riseMs', words: m.follow_control_rise },
		{ time: 'fallMs', words: m.follow_control_fall }
	] as const;
	/** The shape of each speed after a hit. */
	const SHAPES: Record<Speed, string> = {
		snappy: 'M1 15 L4 2 L14 15 L38 15',
		smooth: 'M1 15 C6 2 9 2 13 2 C20 2 22 15 32 15 L38 15',
		slow: 'M1 15 C10 2 14 2 18 2 C28 2 30 13 38 14'
	};

	const follow = $derived(isFollow(value) ? value : undefined);
	const source = $derived(signals.find(({ id }) => id === follow?.follow));
	let open = $state(false);
	let allSignals = $state(false);
	let times = $state(false);
	const choices = $derived.by(() => {
		if (allSignals) return signals;
		const ids = [...new Set([...COMMON, follow?.follow])];
		return ids.flatMap((id) => signals.find((signal) => signal.id === id) ?? []);
	});

	let root = $state<HTMLElement>();
	/** The first of these that is there. */
	async function focus(...parts: string[]) {
		await tick();
		const found = parts.map((part) => root?.querySelector<HTMLElement>(part));
		found.find((each) => each)?.focus();
	}
	async function show() {
		open = true;
		await focus('input[type="radio"]:checked', 'input[type="radio"]');
	}
	async function close() {
		open = false;
		await focus('[data-opens]');
	}
	function stop() {
		onstop();
		void close();
	}

	$effect(() => {
		if (open && root && !preferences.previewsPaused) return onheard(metersIn(root));
	});

	function choose({ id, kind }: Signal) {
		if (follow) {
			// Smoothing a ramp would blur where it starts again.
			const speed = kind === 'ramp' ? 'snappy' : (speedOf(follow, signals) ?? 'snappy');
			onfollow(atSpeed({ ...follow, follow: id }, speed));
			return;
		}
		// It moves between the lowest and what it was, so that the loudest looks like before.
		const was = value as number;
		onfollow({ follow: id, from: min, to: was > min ? was : max });
	}
</script>

<!-- Its own box only when there is something wider than a button to show. -->
<!-- svelte-ignore a11y_no_noninteractive_element_interactions (Escape closes the panel) -->
<div
	bind:this={root}
	role="group"
	aria-label={m.follow_control_group({ label })}
	class={[open || follow ? 'w-full' : 'shrink-0']}
	onkeydown={(event) => event.key === 'Escape' && open && (event.stopPropagation(), void close())}
>
	{#if open}
		<div class="my-1 grid gap-4 rounded-lg border bg-background/60 p-3">
			<div class="flex flex-wrap items-center justify-between gap-2">
				<p class="text-sm font-semibold">
					{(follow ? m.follow_control_follows : m.follow_control_could)({ label })}
				</p>
				<div class="flex gap-1">
					{#if follow}
						<Button variant="ghost" class="h-10 md:h-8" onclick={stop}>
							{m.follow_control_stop()}
						</Button>
					{/if}
					<Button variant="outline" class="h-10 md:h-8" onclick={close}>
						{follow ? m.action_done() : m.action_cancel()}
					</Button>
				</div>
			</div>

			<fieldset class="grid gap-1.5">
				<legend class="mb-1.5 text-sm text-muted-foreground">{m.follow_control_what()}</legend>
				<div class="grid grid-cols-[repeat(auto-fill,minmax(6.5rem,1fr))] gap-1.5">
					{#each choices as signal (signal.id)}
						<label
							title={signal.help}
							class="grid min-h-11 cursor-pointer content-center gap-1 rounded-md border px-2.5 py-1.5 text-sm has-checked:border-primary has-checked:ring-1 has-checked:ring-primary has-focus-visible:ring-3 has-focus-visible:ring-ring/50"
						>
							<input
								type="radio"
								name="{uid}-what"
								class="sr-only"
								checked={follow?.follow === signal.id}
								onchange={() => choose(signal)}
							/>
							{signal.name}
							{#if !preferences.previewsPaused}
								<span class="h-1 overflow-hidden rounded-full bg-muted" aria-hidden="true">
									<span data-meter={signal.id} class="block h-full origin-left scale-x-0 bg-primary"
									></span>
								</span>
							{/if}
						</label>
					{/each}
				</div>
				<div class="flex flex-wrap gap-1.5">
					{#if signals.length > choices.length || allSignals}
						<Button
							variant="ghost"
							class="h-10 md:h-8"
							aria-expanded={allSignals}
							onclick={() => (allSignals = !allSignals)}
						>
							{allSignals ? m.follow_control_fewer() : m.follow_control_more()}
						</Button>
					{/if}
					{#if onformula}
						<Button variant="ghost" class="h-10 md:h-8" onclick={onformula}>
							{m.follow_control_formula()}
						</Button>
					{/if}
				</div>
			</fieldset>

			{#if follow}
				<fieldset class="grid gap-1">
					<legend class="mb-1 text-sm text-muted-foreground">{m.follow_control_how_far()}</legend>
					{#each ENDS as { end, words, named, numbered } (end)}
						<div class="flex items-center gap-3">
							<span class="w-20 shrink-0 text-sm">{words()}</span>
							<div class="min-w-0 flex-1">
								<SliderControl
									label={named({ label })}
									value={follow[end]}
									{min}
									{max}
									{step}
									{percentOf}
									disabled={false}
									onchange={(next) => onfollow({ ...follow, [end]: next })}
								/>
							</div>
							<NumberInput
								aria-label={numbered({ label })}
								class="w-18"
								value={follow[end]}
								{min}
								{max}
								{step}
								{percentOf}
								keeps
								onchange={(next) => next !== null && onfollow({ ...follow, [end]: next })}
							/>
						</div>
					{/each}
				</fieldset>

				{#if source?.kind === 'ramp'}
					<p class="text-sm text-muted-foreground">
						{m.follow_control_ramp({ signal: source.name })}
					</p>
				{:else}
					<fieldset class="grid gap-1.5">
						<legend class="mb-1.5 text-sm text-muted-foreground">
							{m.follow_control_how_quickly()}
						</legend>
						<div class="grid grid-cols-3 gap-1.5">
							{#each SPEEDS as speed (speed)}
								<label
									class="grid min-h-11 cursor-pointer justify-items-center gap-1 rounded-md border px-2 py-1.5 text-sm has-checked:border-primary has-checked:ring-1 has-checked:ring-primary has-focus-visible:ring-3 has-focus-visible:ring-ring/50"
								>
									<input
										type="radio"
										name="{uid}-speed"
										class="sr-only"
										checked={speedOf(follow, signals) === speed}
										onchange={() => onfollow(atSpeed(follow, speed))}
									/>
									<svg
										viewBox="0 0 39 17"
										class="h-4 w-10 text-muted-foreground"
										aria-hidden="true"
									>
										<path d={SHAPES[speed]} fill="none" stroke="currentColor" stroke-width="1.5" />
									</svg>
									{SPEED_NAMES[speed]()}
								</label>
							{/each}
						</div>
						<Button
							variant="ghost"
							class="h-10 justify-self-start md:h-8"
							aria-expanded={times}
							onclick={() => (times = !times)}
						>
							{times ? m.follow_control_hide_times() : m.follow_control_set_times()}
						</Button>
						{#if times}
							{#each TIMES as { time, words } (time)}
								<label class="flex items-center justify-between gap-3 text-sm">
									{words()}
									<NumberInput
										class="w-24"
										value={timesOf(follow, signals)[time]}
										min={0}
										max={10000}
										step={1}
										onchange={(next) => next !== null && onfollow({ ...follow, [time]: next })}
									/>
								</label>
							{/each}
						{/if}
					</fieldset>
				{/if}
			{/if}
		</div>
	{:else if follow}
		<div class="flex min-h-10 items-center justify-between gap-2">
			<p class="min-w-0 text-sm">
				<span class="block">{label}</span>
				<span class="block text-muted-foreground">
					{followSentence(follow, signals, percentOf)}
				</span>
			</p>
			<Button
				data-opens
				variant="outline"
				class="h-10 md:h-8"
				aria-label={m.follow_control_edit_label({ label })}
				onclick={show}
			>
				{m.follow_control_edit()}
			</Button>
		</div>
	{:else}
		<Button
			data-opens
			variant="ghost"
			class="h-10 text-muted-foreground md:h-8"
			aria-label={m.follow_control_button_label({ label })}
			onclick={show}
		>
			{m.follow_control_button()}
		</Button>
	{/if}
	<ErrorText message={error} />
</div>
