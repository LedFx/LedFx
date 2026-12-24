<!-- The effects a person made their own, and the ready-made ones to start from. -->
<script lang="ts">
	import type { ComponentProps } from 'svelte';
	import { messageOf } from '$lib/api/errors';
	import type { EffectRecipe, VirtualId } from '$lib/api/types';
	import { askFor } from '$lib/builder/asked';
	import RecipeGallery from '$lib/components/recipe-gallery.svelte';
	import ErrorText from '$lib/components/error-text.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import ChooseLight from '$lib/components/choose-light.svelte';
	import SavedEffect from '$lib/components/saved-effect.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { tellSwitchedOff } from '$lib/switched-off';
	import { byName, freeName } from '$lib/text';

	/** The light whose page led here. */
	let { id }: { id?: VirtualId } = $props();
	const ledfx = useLedFx();

	const light = $derived(id ? ledfx.virtual(id) : undefined);
	const saved = $derived(ledfx.savedEffects.toSorted(byName));
	const taken = $derived([...ledfx.effectTypes, ...ledfx.savedEffects].map(({ name }) => name));
	const recipes = ledfx.api.effectRecipes();

	let copying = $state(false);
	let question = $state.raw<Omit<ComponentProps<typeof ChooseLight>, 'open' | 'light'>>();
	let asking = $state(false);
	function askToRun(effect: string, title: string, description: string) {
		question = {
			title,
			description,
			action: m.own_effects_run_action(),
			cancel: m.own_effects_not_now(),
			choose: async (id) => {
				tellSwitchedOff(ledfx, await ledfx.api.startEffect(id, effect));
				goTo({ name: 'light', id });
			}
		};
		asking = true;
	}
	/** On the light whose page led here, or on one that is asked for. Without an effect: a new one. */
	function edit(effect: string | undefined, title: string, action: string) {
		const choose = async (id: VirtualId) => {
			askFor(id, effect);
			goTo({ name: 'effect-editor', id, effect });
		};
		if (light) return void choose(light.id);
		question = { title, description: m.own_effects_change_about(), action, choose };
		asking = true;
	}

	async function choose({ name: asked, definition }: EffectRecipe) {
		const name = freeName(asked, taken);
		copying = true;
		await attempt(m.own_effects_not_saved({ name }), async () => {
			const effect = await ledfx.api.addSavedEffect(name, definition);
			if (ledfx.virtuals.length > 0) {
				askToRun(effect, m.own_effects_saved({ name }), m.own_effects_run_about_saved());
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
							askToRun(
								effect.id,
								m.own_effects_run_title({ name: effect.name }),
								m.own_effects_run_about()
							)}
						onchange={() =>
							edit(effect.id, m.own_effects_change_title({ name: effect.name }), m.action_change())}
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
		<RecipeGallery
			recipes={ready}
			disabled={copying || !ledfx.loaded}
			onchoose={choose}
			onblank={ledfx.virtuals.length > 0
				? () => edit(undefined, m.own_effects_blank_title(), m.own_effects_blank_action())
				: undefined}
		/>
	{:catch error}
		<ErrorText message={messageOf(error)} />
	{/await}
</section>

{#if question}
	<ChooseLight bind:open={asking} light={light?.id} {...question} />
{/if}
