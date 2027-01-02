<!-- For whoever looks for the Blender: a ready-made effect of one's own does the same, and more. -->
<script lang="ts">
	import { messageOf } from '$lib/api/errors';
	import type { EffectRecipe } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import ErrorText from './error-text.svelte';
	import RecipeGallery from './recipe-gallery.svelte';

	interface Props {
		/** An effect is being started: no second one. */
		disabled?: boolean;
		onchoose: (recipe: EffectRecipe) => void;
	}
	let { disabled, onchoose }: Props = $props();

	const recipes = useLedFx().api.effectRecipes();
</script>

<section aria-label={m.light_page_own_effect()}>
	<h3 class="mb-2 text-sm text-muted-foreground">{m.light_page_own_effect()}</h3>
	{#await recipes then ready}
		<RecipeGallery
			recipes={ready.filter(({ id }) => id === 'blend-two-effects')}
			{disabled}
			{onchoose}
		/>
	{:catch error}
		<ErrorText message={messageOf(error)} />
	{/await}
</section>
