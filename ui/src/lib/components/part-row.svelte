<!-- A part of an effect that shows others: its live picture, its effect, and a way to change it. -->
<script lang="ts">
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import { m } from '$lib/paraglide/messages.js';
	import { lightShownBy, type Part } from '$lib/parts';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { firstNames } from '$lib/text';
	import LightPreview from './light-preview.svelte';

	interface Props {
		part: Part;
		/** Opens it in place. Without it, this leads to the page of the light. */
		onopen?: (key: string) => void;
	}
	let { part, onopen }: Props = $props();
	const ledfx = useLedFx();

	const { light, isOwn, label } = $derived(part);
	const effect = $derived.by(() => {
		if (part.effect) return ledfx.effectName(part.effect.type);
		return isOwn ? m.part_row_choose() : m.shared_no_effect();
	});
	const note = $derived.by(() => {
		if (isOwn) {
			const other = part.effect ? lightShownBy(ledfx, part.effect) : undefined;
			if (other === undefined) return '';
			if (!other) return m.part_row_no_light();
			if (!other.effect) return m.part_row_shows_nothing({ name: other.name });
			return other.active ? other.name : m.part_row_shows_off({ name: other.name });
		}
		if (light.effect && !light.active) return m.part_row_off();
		if (part.hasLeds) return m.part_row_leds();
		const { alsoIn } = part;
		return alsoIn.length > 0
			? m.part_row_shared({ count: alsoIn.length, names: firstNames(alsoIn, 2) })
			: '';
	});
	const row = $derived({
		'data-part': part.key,
		class:
			'flex min-w-0 items-center gap-3 rounded-md border p-2 text-left text-sm hover:border-ring'
	});
</script>

{#snippet content()}
	{#if isOwn && !part.effect}
		<span class="grid aspect-[8/5] w-19 shrink-0 place-items-center rounded-sm bg-stage">
			<PlusIcon class="size-4 text-stage-foreground" aria-hidden="true" />
		</span>
	{:else}
		<span class="w-19 shrink-0" aria-hidden="true">
			<LightPreview {light} part={isOwn ? part : undefined} small />
		</span>
	{/if}
	<span class="min-w-0 flex-1">
		<span class="sr-only">
			{isOwn
				? m.part_row_own({ part: label })
				: m.part_row_from({ part: label, light: light.name })}
		</span>
		<span class="block truncate">{effect}</span>
		{#if note}
			<span class="block wrap-anywhere text-muted-foreground">{note}</span>
		{/if}
	</span>
	<span class="flex shrink-0 items-center gap-1 text-muted-foreground">
		{#if part.effect || !isOwn}{m.action_change()}{/if}<ChevronRightIcon
			class="size-4"
			aria-hidden="true"
		/>
	</span>
{/snippet}

{#if onopen}
	<button type="button" {...row} onclick={() => onopen(part.key)}>{@render content()}</button>
{:else}
	<a {...row} href={href({ name: 'light', id: light.id })}>{@render content()}</a>
{/if}
