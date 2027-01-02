<!-- Changes what one of a person's own effects is made of, on a light, or makes a new one there. -->
<script lang="ts">
	import { untrack, type ComponentProps } from 'svelte';
	import { messageOf } from '$lib/api/errors';
	import type { VirtualId } from '$lib/api/types';
	import { takeAsked } from '$lib/builder/asked';
	import { emptyLook } from '$lib/builder/look';
	import { lookOn } from '$lib/builder/on-light';
	import EffectEditor from '$lib/components/builder/effect-editor.svelte';
	import EmptyState from '$lib/components/empty-state.svelte';
	import ErrorText from '$lib/components/error-text.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import NotFoundPage from './not-found-page.svelte';

	/** effect: none for a new one. */
	let { id, effect: type }: { id: VirtualId; effect?: string } = $props();
	const ledfx = useLedFx();

	const asked = untrack(() => takeAsked(id, type));
	const light = $derived(ledfx.virtual(id));
	const saved = $derived(ledfx.savedEffects.find((each) => each.id === type));
	const looks = $derived.by(() => {
		if (!type) {
			const empty = emptyLook(m.effect_editor_new());
			return { saved: empty, now: asked?.start ?? empty, own: {} };
		}
		return saved && light && lookOn(saved, light, ledfx.effectFields(type));
	});
	const nodes = ledfx.api.effectNodes();

	/** Stays, also when the light or the effect is removed meanwhile: somebody's work is in it. */
	let opened =
		$state.raw<
			Pick<ComponentProps<typeof EffectEditor>, 'light' | 'effect' | 'saved' | 'start' | 'own'>
		>();
	$effect.pre(() => {
		if (opened || !ledfx.loaded || !light || !looks) return;
		opened = { light, effect: saved, saved: looks.saved, start: looks.now, own: looks.own };
	});
</script>

{#if opened}
	{#await nodes then nodes}
		<EffectEditor {...opened} {...nodes} asked={!!asked} />
	{:catch error}
		<ErrorText message={messageOf(error)} />
	{/await}
{:else if ledfx.loaded}
	{#if !light || !saved}
		<NotFoundPage />
	{:else}
		<PageHeader
			back={{ to: href({ name: 'own-effects', id }), label: m.own_effects_title() }}
			title={saved.name}
		/>
		<EmptyState title={m.effect_editor_unreadable()}>
			{m.effect_editor_unreadable_about()}
		</EmptyState>
	{/if}
{/if}
