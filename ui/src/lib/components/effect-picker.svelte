<script lang="ts">
	import type { Snippet } from 'svelte';
	import type { EffectType } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { byName, isFound } from '$lib/text';
	import EffectPicture from './effect-picture.svelte';
	import FilterChips from './filter-chips.svelte';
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
	}
	let { effects, current, starting, onchoose, next }: Props = $props();

	let search = $state('');
	let only = $state<string>();

	const categories = $derived([...new Set(effects.map(({ category }) => category))].toSorted());
	/** By what people call it too. Those with such a name come first. */
	const found = $derived(
		effects
			.filter(({ name, category, summary, searchWords }) =>
				isFound(search, name, category, summary ?? '', ...searchWords)
			)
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

<div class="mb-5 grid gap-3">
	<SearchField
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
					<div class="relative grid">
						<PictureTile
							name={effect.name}
							about={effect.summary ?? undefined}
							current={effect.id === current}
							starting={effect.id === starting}
							onclick={() => onchoose(effect.id)}
						>
							<EffectPicture type={effect.id} />
						</PictureTile>
						{#if effect.id === current}{@render next?.()}{/if}
					</div>
				{/each}
			</div>
		</section>
	{:else}
		<p class="text-sm text-muted-foreground">
			{only
				? m.effect_picker_none_of({ category: only, search })
				: m.effect_picker_none({ search })}
			<button
				type="button"
				class="text-link"
				onclick={() => {
					search = '';
					only = undefined;
				}}
			>
				{m.effect_picker_show_all()}
			</button>
		</p>
	{/each}
</div>
