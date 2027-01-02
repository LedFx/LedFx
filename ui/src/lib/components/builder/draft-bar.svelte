<!-- What the light shows of the draft, and the ways off it and back. -->
<script lang="ts">
	import DrumIcon from '@lucide/svelte/icons/drum';
	import SteadyText from '$lib/components/steady-text.svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import type { DraftState } from './types';

	interface Props {
		draft: DraftState;
		/** The names of its layers: each can be the slowest one. */
		layers?: readonly string[];
		/** Without it, there is no other light. */
		onotherlight?: () => void;
		/** Gives the light back what it did. */
		onputback: () => void;
		/** Puts the draft on its light, also when it was there before. */
		onshow: () => void;
		/** Whether it is to hear a made-up beat. */
		ontestbeat: (hears: boolean) => void;
	}
	let { draft, layers = [], onotherlight, onputback, onshow, ontestbeat }: Props = $props();

	const LOST: Record<NonNullable<DraftState['lost']>, (of: { light: string }) => string> = {
		effect: m.draft_bar_lost_effect,
		off: m.draft_bar_lost_off,
		other_draft: m.draft_bar_lost_other_draft,
		other_light: m.draft_bar_lost_other_light,
		gone: m.draft_bar_lost_gone,
		failed: m.draft_bar_lost_failed,
		too_slow: m.draft_bar_lost_too_slow,
		ended: m.draft_bar_lost_ended
	};
	const light = $derived({ light: draft.light });
	const headline = $derived(
		(draft.isOn
			? m.draft_bar_on
			: draft.lost
				? LOST[draft.lost]
				: draft.wasShown
					? m.draft_bar_given_back
					: m.draft_bar_not_shown)(light)
	);
	const action = $derived.by(() => {
		if (draft.isOn) {
			if (!draft.before) return m.draft_bar_turn_off(light);
			if (draft.isSameEffect) return m.draft_bar_saved_version();
			return m.draft_bar_put_back({ name: draft.before });
		}
		if (draft.lost === 'off') return m.draft_bar_turn_on(light);
		return draft.wasShown ? m.draft_bar_return(light) : m.draft_bar_show(light);
	});

	const SLOWED = {
		half_size: [m.draft_bar_coarser, m.draft_bar_coarser_for],
		half_rate: [m.draft_bar_less_often, m.draft_bar_less_often_for]
	} as const;
	const stale = $derived(draft.isOn ? m.draft_bar_stale(light) : m.draft_bar_stale_screen());
	const dark = $derived(draft.isOn ? m.draft_bar_dark(light) : m.draft_bar_dark_screen());
	/** One at a time, what matters most first. They come and go while somebody drags a slider. */
	const note = $derived.by(() => {
		if (!draft.isOn && !draft.isOnScreen) return '';
		if (draft.isStale) return stale;
		if (draft.isDark) return dark;
		if (draft.slowed) {
			const [slowed, slowedFor] = SLOWED[draft.slowed];
			return draft.slowest ? slowedFor({ name: draft.slowest }) : slowed();
		}
		return draft.isOnScreen ? m.draft_bar_on_screen() : '';
	});
	const notes = $derived([
		stale,
		dark,
		m.draft_bar_on_screen(),
		...Object.values(SLOWED).flatMap(([slowed, slowedFor]) => [
			slowed(),
			...layers.map((name) => slowedFor({ name }))
		])
	]);
</script>

<!-- It stays on top of the settings, so on a phone it has to be low. -->
<div class="flex flex-wrap items-center gap-x-2 gap-y-1">
	<p role="status" class="flex min-w-0 flex-1 basis-48 items-center gap-2 text-sm font-medium">
		<span
			aria-hidden="true"
			class={['size-2 shrink-0 rounded-full', draft.isOn ? 'bg-primary' : 'border border-input']}
		></span>
		<span class="min-w-0 wrap-anywhere">{headline}</span>
	</p>
	{#if draft.isOn || draft.isOnScreen}
		<Button
			variant="ghost"
			class="h-10 aria-pressed:bg-accent md:h-8"
			aria-pressed={draft.hearsTest}
			title={m.draft_bar_test_beat_about()}
			onclick={() => ontestbeat(!draft.hearsTest)}
		>
			<DrumIcon />{m.draft_bar_test_beat()}
		</Button>
	{/if}
	<div class="flex max-w-full flex-wrap items-center gap-2">
		{#if draft.isOn || draft.lost !== 'gone'}
			<!-- One button, so that the focus stays on it. -->
			<Button
				variant="outline"
				class="h-10 max-w-full md:h-8"
				onclick={draft.isOn ? onputback : onshow}
			>
				<span class="truncate">{action}</span>
			</Button>
		{/if}
		{#if onotherlight}
			<Button variant="ghost" class="h-10 md:h-8" onclick={onotherlight}>
				{m.draft_bar_other()}
			</Button>
		{/if}
	</div>
	<div role="status" class="w-full pl-4 text-sm text-muted-foreground">
		<SteadyText others={notes} class="wrap-anywhere">{note}</SteadyText>
	</div>
</div>
