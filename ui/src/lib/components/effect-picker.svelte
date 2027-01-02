<script lang="ts">
	import LightbulbIcon from '@lucide/svelte/icons/lightbulb';
	import type { Snippet } from 'svelte';
	import type { EffectType } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { byName, isFound } from '$lib/text';
	import EffectPicture from './effect-picture.svelte';
	import FilterChips from './filter-chips.svelte';
	import NoMatch from './no-match.svelte';
	import PictureTile from './picture-tile.svelte';
	import SearchField from './search-field.svelte';

	interface Props {
		effects: EffectType[];
		/** The type of the running effect. */
		current?: string;
		/** The type of an effect that is being started. */
		starting?: string;
		onchoose: (type: string) => void;
		/** Comes after the running one, for the keyboard. */
		next?: Snippet;
		/**
		 * An effect that only some lights still offer, and what leads on from there whoever searches for it on
		 * the others.
		 */
		old?: { effect: EffectType; isOffered: boolean; instead: Snippet };
	}
	let { effects, current, starting, onchoose, next, old }: Props = $props();

	let search = $state('');
	let only = $state<string>();
	let field = $state<SearchField>();

	function showAll() {
		search = '';
		only = undefined;
		field?.focus();
	}

	/** By what people call it too. */
	const isSought = ({ name, category, summary, searchWords }: EffectType) =>
		isFound(search, name, category, summary ?? '', ...searchWords);
	const isOldFound = $derived(
		!!old && (!only || only === old.effect.category) && isSought(old.effect)
	);
	const isOldShown = $derived(isOldFound && (old!.isOffered || search.trim() !== ''));
	const categories = $derived([...new Set(effects.map(({ category }) => category))].toSorted());
	/** Those with such a name come first. */
	const found = $derived(
		effects
			.filter(isSought)
			.toSorted(
				(a, b) => Number(isFound(search, b.name)) - Number(isFound(search, a.name)) || byName(a, b)
			)
	);
	const sections = $derived(
		categories
			.filter((category) => !only || category === only)
			.map((category) => ({
				category,
				effects: found.filter((effect) => effect.category === category)
			}))
			.filter((section) => section.effects.length > 0)
	);
</script>

{#snippet tile(effect: EffectType)}
	<div class="relative grid">
		<PictureTile
			name={effect.name}
			about={effect.summary ?? undefined}
			current={effect.id === current}
			starting={effect.id === starting}
			onclick={() => onchoose(effect.id)}
		>
			{#if effect.onlyAsPart}
				<span class="grid aspect-2/1 place-items-center bg-stage text-stage-foreground">
					<LightbulbIcon class="size-6" aria-hidden="true" />
				</span>
			{:else}
				<EffectPicture type={effect.id} />
			{/if}
		</PictureTile>
		{#if effect.id === current}{@render next?.()}{/if}
	</div>
{/snippet}

<div class="mb-5 grid gap-3">
	<SearchField
		bind:this={field}
		bind:value={search}
		label={m.effect_picker_search()}
		placeholder={m.effect_picker_search_all({ count: effects.length })}
		class="max-w-sm"
	/>
	<FilterChips label={m.effect_picker_category()} options={categories} bind:value={only} />
</div>

<div class="grid gap-6">
	{#each sections as section (section.category)}
		<section aria-label={section.category}>
			<h3 class="mb-2 text-sm text-muted-foreground">{section.category}</h3>
			<div class="grid grid-cols-[repeat(auto-fill,minmax(8.25rem,1fr))] gap-3">
				{#each section.effects as effect (effect.id)}
					{@render tile(effect)}
				{/each}
			</div>
		</section>
	{:else}
		{#if !isOldShown}
			<NoMatch
				text={only
					? m.effect_picker_none_of({ category: only, search })
					: m.effect_picker_none({ search })}
				{showAll}
			/>
		{/if}
	{/each}
	<!-- Last, so that it moves nothing when LedFx tells late that it is offered. -->
	{#if old && isOldShown}
		{#if old.isOffered}
			<section aria-label={m.effect_picker_old()}>
				<h3 class="mb-2 text-sm text-muted-foreground">{m.effect_picker_old()}</h3>
				<div class="grid grid-cols-[repeat(auto-fill,minmax(8.25rem,1fr))] gap-3">
					{@render tile(old.effect)}
				</div>
			</section>
		{:else}
			{@render old.instead()}
		{/if}
	{/if}
</div>
