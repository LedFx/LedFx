<!-- The effects a person made their own, and the ready-made ones to start from. -->
<script lang="ts">
	import { messageOf } from '$lib/api/errors';
	import type { EffectRecipe, VirtualId } from '$lib/api/types';
	import RecipeGallery from '$lib/components/recipe-gallery.svelte';
	import ErrorText from '$lib/components/error-text.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import RunEffect from '$lib/components/run-effect.svelte';
	import SavedEffect from '$lib/components/saved-effect.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName, freeName } from '$lib/text';

	/** The light whose page led here. */
	let { id }: { id?: VirtualId } = $props();
	const ledfx = useLedFx();

	const light = $derived(id ? ledfx.virtual(id) : undefined);
	const saved = $derived(ledfx.savedEffects.toSorted(byName));
	const taken = $derived([...ledfx.effectTypes, ...ledfx.savedEffects].map(({ name }) => name));
	const recipes = ledfx.api.effectRecipes();

	let copying = $state(false);
	let running = $state.raw<{ effect: string; title: string; description: string }>();
	let asking = $state(false);
	function ask(effect: string, title: string, description: string) {
		running = { effect, title, description };
		asking = true;
	}

	async function choose({ name: asked, definition }: EffectRecipe) {
		const name = freeName(asked, taken);
		copying = true;
		await attempt(m.own_effects_not_saved({ name }), async () => {
			const effect = await ledfx.api.addSavedEffect(name, definition);
			if (ledfx.virtuals.length > 0) {
				ask(effect, m.own_effects_saved({ name }), m.run_effect_about_saved());
			}
		});
		copying = false;
	}
</script>

<PageHeader
	back={light
		? { to: href({ name: 'light', id: light.id }), label: light.name }
		: { to: href({ name: 'lights' }), label: m.page_lights() }}
	title={m.own_effects_title()}
	summary={m.own_effects_about()}
/>

{#if saved.length > 0}
	<section aria-labelledby="yours" class="mb-8">
		<h2 id="yours" class="font-semibold">{m.own_effects_yours()}</h2>
		<p class="mb-2 max-w-prose text-sm text-muted-foreground">{m.own_effects_yours_about()}</p>
		<ul class="grid gap-2">
			{#each saved as effect (effect.id)}
				<li>
					<SavedEffect
						{effect}
						{taken}
						onrun={() =>
							ask(effect.id, m.own_effects_run_title({ name: effect.name }), m.run_effect_about())}
					/>
				</li>
			{/each}
		</ul>
	</section>
{/if}

<section aria-labelledby="ready">
	<h2 id="ready" class="mb-2 font-semibold">{m.own_effects_recipes()}</h2>
	{#await recipes then ready}
		<!-- Until what is saved has been read, a free name can't be told. -->
		<RecipeGallery recipes={ready} disabled={copying || !ledfx.loaded} onchoose={choose} />
	{:catch error}
		<ErrorText message={messageOf(error)} />
	{/await}
</section>

{#if running}
	<RunEffect bind:open={asking} light={light?.id} {...running} />
{/if}
