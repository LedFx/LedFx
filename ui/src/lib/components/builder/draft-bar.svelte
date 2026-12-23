<!-- What the light shows of the draft, and the ways off it and back. -->
<script lang="ts">
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import type { DraftState } from './types';

	interface Props {
		draft: DraftState;
		/** Without it, there is no other light. */
		onotherlight?: () => void;
		/** Gives the light back what it did. */
		onputback: () => void;
		/** Puts the draft on its light, also when it was there before. */
		onshow: () => void;
	}
	let { draft, onotherlight, onputback, onshow }: Props = $props();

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
	const notes = $derived(
		draft.isOn
			? [
					draft.isStale && m.draft_bar_stale(light),
					draft.slowed === 'half_size' && m.draft_bar_coarser(),
					draft.slowed === 'half_rate' && m.draft_bar_less_often(),
					draft.isDark && m.draft_bar_dark(light)
				].filter((note) => note !== false)
			: []
	);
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
	<div class="flex max-w-full flex-wrap items-center gap-2">
		{#if draft.isOn}
			<Button variant="outline" class="h-10 max-w-full md:h-8" onclick={onputback}>
				<span class="truncate">
					{#if !draft.before}
						{m.draft_bar_turn_off(light)}
					{:else if draft.isSameEffect}
						{m.draft_bar_saved_version()}
					{:else}
						{m.draft_bar_put_back({ name: draft.before })}
					{/if}
				</span>
			</Button>
		{:else if draft.lost !== 'gone'}
			<Button variant="outline" class="h-10 max-w-full md:h-8" onclick={onshow}>
				<span class="truncate">
					{(draft.lost === 'off'
						? m.draft_bar_turn_on
						: draft.wasShown
							? m.draft_bar_return
							: m.draft_bar_show)(light)}
				</span>
			</Button>
		{/if}
		{#if onotherlight}
			<Button variant="ghost" class="h-10 md:h-8" onclick={onotherlight}>
				{m.draft_bar_other()}
			</Button>
		{/if}
	</div>
	<div
		role="status"
		class={notes.length === 0 ? 'sr-only' : 'w-full pl-4 text-sm text-muted-foreground'}
	>
		{#each notes as note (note)}<p>{note}</p>{/each}
	</div>
</div>
