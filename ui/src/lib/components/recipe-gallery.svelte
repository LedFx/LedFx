<!-- The way in: things that already move. One press makes a copy to change. -->
<script lang="ts">
	import type { EffectRecipe } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import Film from './film.svelte';

	interface Props {
		recipes: readonly EffectRecipe[];
		/** A copy is being made: no second one. */
		disabled?: boolean;
		onchoose: (recipe: EffectRecipe) => void;
		/** To start from nothing. */
		onblank?: () => void;
	}
	let { recipes, disabled = false, onchoose, onblank }: Props = $props();

	/** Said only of one that looks better on some lights than on others. */
	const SUITS: Record<EffectRecipe['suits'], (() => string) | undefined> = {
		strip: m.recipe_gallery_suits_strip,
		matrix: m.recipe_gallery_suits_matrix,
		both: undefined
	};
</script>

<div class="grid grid-cols-1 gap-3 sm:grid-cols-[repeat(auto-fill,minmax(15rem,1fr))]">
	{#each recipes as recipe (recipe.id)}
		{const suits = $derived(SUITS[recipe.suits])}
		<button
			type="button"
			class="grid content-start gap-1 rounded-lg border bg-card p-3 text-left wrap-anywhere hover:border-ring disabled:opacity-50"
			{disabled}
			onclick={() => onchoose(recipe)}
		>
			<Film {recipe} />
			<span class="font-medium">{recipe.name}</span>
			<span class="text-sm">{recipe.help}</span>
			{#if suits}<span class="text-xs text-muted-foreground">{suits()}</span>{/if}
		</button>
	{/each}
	{#if onblank}
		<button
			type="button"
			class="grid content-start gap-1 rounded-lg border border-dashed p-3 text-left hover:border-ring"
			onclick={onblank}
		>
			<span class="font-medium">{m.recipe_gallery_blank()}</span>
			<span class="text-sm">{m.recipe_gallery_blank_about()}</span>
		</button>
	{/if}
</div>
