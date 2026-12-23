<!-- Changes what an effect is made of, while a light shows it. Make a new one ({#key}) for another. -->
<script lang="ts">
	import { onDestroy, onMount, untrack } from 'svelte';
	import type { SavedEffect, Use, Virtual } from '$lib/api/types';
	import { DraftSession } from '$lib/builder/draft-session.svelte';
	import { History } from '$lib/builder/history.svelte';
	import type { Look } from '$lib/builder/look';
	import type { Signal } from '$lib/builder/signals';
	import { errorsOf, toDefinition } from '$lib/builder/wire';
	import ChooseLight from '$lib/components/choose-light.svelte';
	import ConfirmDialog from '$lib/components/confirm-dialog.svelte';
	import LightPreview from '$lib/components/light-preview.svelte';
	import NameDialog from '$lib/components/name-dialog.svelte';
	import UseList from '$lib/components/use-list.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { connection } from '$lib/state/connection.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { watchUnsaved } from '$lib/state/unsaved';
	import { freeName } from '$lib/text';
	import EditorLayout from './editor-layout.svelte';
	import type { NodeType } from './types';

	interface Props {
		/** The light to begin on. */
		light: Virtual;
		effect: SavedEffect;
		saved: Look;
		/** What to begin with: the saved one, with the light's own settings. */
		start: Look;
		types: readonly NodeType[];
		mixing: NodeType;
		signals: readonly Signal[];
	}
	let { light: first, effect: base, saved, start, types, mixing, signals }: Props = $props();
	const ledfx = useLedFx();

	const { id } = untrack(() => base);
	let lightId = $state(untrack(() => first.id));
	const light = $derived(ledfx.virtual(lightId));
	// The lights are read again and again, and give these anew each time.
	const before = untrack(() => ({ saved, start }));
	const history = new History(before.start);
	const session = new DraftSession(
		ledfx,
		id,
		untrack(() => first.id)
	);
	onDestroy(() => session.close());
	$effect(() => {
		void connection.times; // what LedFx didn't answer goes again
		const definition = toDefinition(history.value);
		untrack(() => session.change(definition));
	});

	let isSaved = false;
	onMount(() => watchUnsaved(() => !isSaved && history.value !== before.start));

	const problem = $derived(session.draft?.problem);
	const problems = $derived([
		...session.reasons,
		...(problem ? errorsOf([problem], toDefinition(history.value)) : [])
	]);
	const draft = $derived({
		light: light?.name ?? m.shared_removed_light(),
		before: light?.effect ? ledfx.effectName(light.effect.type) : undefined,
		isSameEffect: light?.effect?.type === id,
		// Until LedFx has answered, it is on its way there.
		isOn: session.draft ? !!session.draft.light : !session.hasEnded && problems.length === 0,
		lost: session.hasEnded ? ('ended' as const) : (session.draft?.lost ?? undefined),
		isStale: problems.length > 0 || !!session.draft?.isStale,
		slowed: session.draft?.slowed ?? undefined
	});

	const show = (light: Parameters<typeof session.show>[0]) =>
		attempt(m.effect_editor_not_shown(), () => session.show(light));
	const putItBack = () =>
		attempt(m.effect_editor_not_shown(), async () => {
			if (session.draft?.lost === 'off') await ledfx.api.turn(lightId, true);
			await session.show(lightId);
		});

	let dialog = $state<'light' | 'save' | 'save-as'>();
	const opens = (which: typeof dialog, open: boolean) => (dialog = open ? which : undefined);
	/** Where else the effect is used, asked for when it is saved. */
	let use = $state.raw<Partial<Use>>({});

	async function save(name?: string) {
		const shows = session.draft?.light;
		await session.save(name);
		isSaved = true;
		goTo(shows ? { name: 'light', id: shows } : { name: 'own-effects' }, { replace: true });
	}
	const askToSave = () =>
		attempt(m.effect_editor_not_saved(), async () => {
			const { lights, scenes } = await ledfx.api.savedEffectUse(id);
			const others = lights.filter((each) => each !== session.draft?.light);
			use = { lights: others, scenes };
			if (others.length + scenes.length > 0) dialog = 'save';
			else await save();
		});
	const taken = $derived([...ledfx.effectTypes, ...ledfx.savedEffects].map(({ name }) => name));
</script>

<svelte:window onpagehide={() => session.end()} />

<EditorLayout
	{history}
	{types}
	{mixing}
	masks={types}
	{signals}
	sources={ledfx.sources}
	{problems}
	{draft}
	onotherlight={ledfx.virtuals.length > 1 ? () => (dialog = 'light') : undefined}
	onputback={() => show(null)}
	onreturn={putItBack}
	isChanged={history.value !== before.saved}
	canSave={problems.length === 0}
	onsave={askToSave}
	onsaveas={() => (dialog = 'save-as')}
	back={light
		? { to: href({ name: 'light', id: light.id }), label: light.name }
		: { to: href({ name: 'own-effects' }), label: m.own_effects_title() }}
>
	{#snippet preview()}
		{#if light}<LightPreview {light} low />{/if}
	{/snippet}
</EditorLayout>

<ChooseLight
	bind:open={() => dialog === 'light', (open) => opens('light', open)}
	title={m.effect_editor_light_title()}
	description={m.effect_editor_light_about()}
	action={m.effect_editor_light_action()}
	choose={async (light) => {
		await session.show(light);
		lightId = light;
	}}
/>
<ConfirmDialog
	bind:open={() => dialog === 'save', (open) => opens('save', open)}
	title={m.effect_editor_save_title({ name: base.name })}
	description={m.effect_editor_save_about()}
	action={m.action_save()}
	variant="default"
	confirm={() => save()}
>
	<UseList {use} />
</ConfirmDialog>
<NameDialog
	bind:open={() => dialog === 'save-as', (open) => opens('save-as', open)}
	title={m.effect_editor_save_as_title()}
	description={m.effect_editor_save_as_about({ name: base.name })}
	initial={freeName(base.name, taken)}
	{taken}
	{save}
/>
