<!-- Changes what an effect is made of, while a light shows it. Make a new one ({#key}) for another. -->
<script lang="ts">
	import { onDestroy, onMount, tick, untrack } from 'svelte';
	import { toast } from 'svelte-sonner';
	import type { SavedEffect, Use, Virtual, VirtualId } from '$lib/api/types';
	import { DraftSession } from '$lib/builder/draft-session.svelte';
	import { BLENDER } from '$lib/builder/from-blender';
	import { History } from '$lib/builder/history.svelte';
	import { same, withDials, type Look } from '$lib/builder/look';
	import type { Signal } from '$lib/builder/signals';
	import { forgetWork, keepWork, turnedOn, workOn, type Work } from '$lib/builder/unsaved-work';
	import { errorsOf, fromDefinition, toDefinition } from '$lib/builder/wire';
	import ChooseLight from '$lib/components/choose-light.svelte';
	import ConfirmDialog from '$lib/components/confirm-dialog.svelte';
	import LightPreview from '$lib/components/light-preview.svelte';
	import LivePicture from '$lib/components/live-picture.svelte';
	import NameDialog from '$lib/components/name-dialog.svelte';
	import { Button } from '$lib/components/ui/button';
	import UseList from '$lib/components/use-list.svelte';
	import { keepFocus } from '$lib/focus';
	import { rowsOf } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href, router } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { connection } from '$lib/state/connection.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { watchUnsaved } from '$lib/state/unsaved';
	import { tellSwitchedOff } from '$lib/switched-off';
	import { freeName } from '$lib/text';
	import EditorLayout from './editor-layout.svelte';
	import type { DraftState, NodeType, OnHeard } from './types';

	interface Props {
		/** The light to begin on. */
		light: Virtual;
		/** None: a new one. */
		effect?: SavedEffect;
		saved: Look;
		/** What to begin with: the saved one, with the light's own settings. A new one may begin with layers. */
		start: Look;
		/** Those settings, by dial. */
		own: Readonly<Record<string, unknown>>;
		/** Whether somebody asked for it on that light. Else it waits for that. */
		asked: boolean;
		/** For a new one that begins with the layers of a light's Blender. */
		turned?: Work;
		types: readonly NodeType[];
		mixing: NodeType;
		signals: readonly Signal[];
	}
	let {
		light: first,
		effect: opened,
		saved,
		start,
		own,
		asked,
		turned,
		types,
		mixing,
		signals
	}: Props = $props();
	const ledfx = useLedFx();

	const id = untrack(() => opened?.id);
	/** What is saved, as far as this page knows it, and what it goes on from. */
	let base = $state.raw<{
		effect: Pick<SavedEffect, 'name' | 'definition'>;
		saved: Look;
		start: Look;
	}>(
		untrack(() => ({
			effect: opened ?? { name: saved.name, definition: toDefinition(start) as never },
			saved,
			start
		}))
	);
	/** The light whose Blender it was. */
	const wasOn = untrack(() => turned && first.id);
	/** Where its work is kept. Not with that on another new one, which would be lost. */
	const kept = id ?? (wasOn && turnedOn(wasOn));
	const history = new History(untrack(() => base.start));
	const isUnsaved = $derived(history.value !== base.start);
	untrack(() => {
		// The browser closed the page before they were saved.
		const work = turned ?? workOn(kept);
		const look = work && fromDefinition(work.now, base.effect.name);
		if (!look || same(work.now, base.effect.definition)) return;
		base = { ...base, effect: { ...base.effect, definition: work.from } };
		history.change(look, { what: m.effect_editor_change_unsaved() });
		toast.info(m.effect_editor_unsaved_back({ name: base.effect.name }));
	});
	const begun = history.value;

	let lightId = $state(untrack(() => first.id));
	const light = $derived(ledfx.virtual(lightId));
	/** Also of a light that was removed meanwhile. */
	let lightName = $state(untrack(() => first.name));
	$effect.pre(() => {
		if (light) lightName = light.name;
	});

	const session = new DraftSession(
		ledfx,
		id ?? null,
		untrack(() => (asked ? first.id : null)),
		untrack(() => ({ pixels: first.pixel_count, rows: rowsOf(first) })),
		wasOn && { light: wasOn, type: BLENDER }
	);
	onDestroy(() => session.close());
	/** Whether the light was to show it, at any time. */
	let wasShown = $state(untrack(() => asked));
	let hasBegun = untrack(() => asked);
	$effect(() => {
		void connection.times; // what LedFx didn't answer goes again
		const definition = toDefinition(history.value);
		hasBegun ||= isUnsaved && history.value !== begun;
		untrack(() => (hasBegun ? session.change(definition) : session.prepare(definition)));
	});
	// The page's title comes only now, after what puts the focus on it.
	onMount(() => void keepFocus());

	let isSaving = $state(false);
	let saving: Promise<unknown> | undefined;
	onMount(() =>
		watchUnsaved(
			() => isUnsaved,
			() => saving
		)
	);
	$effect(() => {
		if (isUnsaved || wasOn)
			keepWork(kept, {
				from: base.effect.definition,
				now: toDefinition(history.value)
			});
		else forgetWork(kept);
	});
	// Whoever leaves has saved it, or was asked. A page that the browser closes doesn't come here.
	onDestroy(() => forgetWork(kept));

	const now = $derived(ledfx.savedEffects.find((each) => each.id === id));
	const isRemoved = $derived(!!id && ledfx.loaded && !now);
	const isOther = (now: SavedEffect | undefined) =>
		!!now && !same(now.definition, base.effect.definition);
	/** Somebody saved another version since. */
	const isNewer = $derived(!isSaving && isOther(now));
	const newer = $derived(isNewer && now ? fromDefinition(now.definition, now.name) : undefined);
	/** Goes on from that version. Undo leads back to this one. */
	function take(saved: Look) {
		const start = Object.keys(own).length > 0 ? withDials(saved, own) : saved;
		base = { effect: now!, saved, start };
		history.change(start, { what: m.effect_editor_change_newer() });
	}
	$effect(() => {
		if (!newer || isUnsaved) return;
		untrack(() => take(newer));
		toast.info(m.effect_editor_newer_shown({ name: base.effect.name }));
	});

	const problem = $derived(session.draft?.problem);
	const problems = $derived([
		...session.reasons,
		...(problem ? errorsOf([problem], toDefinition(history.value)) : [])
	]);
	const lost = $derived.by((): DraftState['lost'] => {
		if (ledfx.loaded && !light) return 'gone';
		if (session.hasEnded) return 'ended';
		const lost = session.draft?.lost ?? undefined;
		// What somebody else tried out there has ended since.
		return lost === 'other_draft' && !light?.draft ? undefined : lost;
	});
	const draftId = $derived(session.draft?.id);
	const pictured = $derived(draftId ? { draft: draftId } : undefined);
	/** What it is drawn on here while no light shows it. */
	const onScreen = $derived(session.draft?.light ? undefined : session.draft?.shape);
	const draft = $derived({
		light: lightName,
		before: light?.effect ? ledfx.effectName(light.effect.type) : undefined,
		isSameEffect: !!id && light?.effect?.type === id,
		wasShown,
		// Until LedFx has answered, it is on its way there.
		isOn: session.draft
			? !!session.draft.light
			: wasShown && !session.hasEnded && problems.length === 0,
		isOnScreen: !!onScreen,
		lost,
		isStale: problems.length > 0 || !!session.draft?.isStale,
		slowed: session.draft?.slowed ?? undefined,
		slowestNode: session.draft?.slowestNode ?? undefined,
		hearsTest: session.sound === 'test'
	});

	const onheard: OnHeard = (listener) => (draftId ? ledfx.onSignals(draftId, listener) : () => {});

	async function show(light: VirtualId | null) {
		hasBegun = true;
		await session.show(light);
		wasShown ||= !!light;
	}
	const putBack = () => attempt(m.effect_editor_not_shown(), () => show(null));
	const putOn = () =>
		attempt(m.effect_editor_not_shown(), async () => {
			if (session.draft?.lost === 'off')
				tellSwitchedOff(ledfx, await ledfx.api.turn(lightId, true));
			await show(lightId);
		});

	let dialog = $state<'light' | 'save' | 'save-as'>();
	const opens = (which: typeof dialog, open: boolean) => (dialog = open ? which : undefined);
	/** Where else the effect is used, asked for when it is saved. */
	let use = $state.raw<Partial<Use>>({});
	const isUsed = $derived(!!use.lights?.length || !!use.scenes?.length);
	/** Whether saving takes the place of a version that somebody else saved. */
	let didReplace = $state(false);
	const replaces = $derived(didReplace || isNewer);

	const save = (name?: string) => (saving = saveAndLeave(name));
	async function saveAndLeave(name?: string) {
		let shows: VirtualId | null;
		const from = router.current;
		const focused = document.activeElement as HTMLElement | null;
		isSaving = true;
		try {
			shows = await session.save(name);
		} catch (error) {
			isSaving = false;
			void tick().then(() => focused?.focus()); // nothing could have it meanwhile
			throw error;
		}
		toast.success(m.effect_editor_saved({ name: name ?? base.effect.name }), {
			description: shows ? m.effect_editor_runs({ light: lightName }) : undefined
		});
		goTo(shows ? { name: 'light', id: shows } : { name: 'own-effects' }, { replace: true, from });
	}
	const askToSave = () =>
		attempt(m.effect_editor_not_saved(), async () => {
			if (!id) return void (dialog = 'save-as');
			// Asked again, as what changed a moment ago may not be here yet.
			const [effects, { lights, scenes }] = await Promise.all([
				ledfx.api.savedEffects(),
				ledfx.api.savedEffectUse(id)
			]);
			didReplace = isOther(effects.find((each) => each.id === id));
			use = { lights: lights.filter((each) => each !== session.draft?.light), scenes };
			if (didReplace || isUsed) dialog = 'save';
			else await save();
		});
	const taken = $derived([...ledfx.effectTypes, ...ledfx.savedEffects].map(({ name }) => name));
</script>

<svelte:window onpagehide={() => session.end()} />

<EditorLayout
	{history}
	saved={id ? base.saved : undefined}
	busy={isSaving}
	{types}
	{mixing}
	masks={types}
	{signals}
	{onheard}
	sources={ledfx.sources}
	{problems}
	{draft}
	onotherlight={ledfx.virtuals.some((each) => each.id !== lightId)
		? () => (dialog = 'light')
		: undefined}
	onputback={putBack}
	onshow={putOn}
	ontestbeat={(hears) =>
		attempt(m.effect_editor_not_heard(), () => session.listenTo(hears ? 'test' : 'live'))}
	status={history.value === base.saved
		? id
			? m.shared_saved()
			: undefined
		: isUnsaved || !id
			? m.editor_layout_not_saved()
			: m.effect_editor_own_settings({ light: first.name })}
	canReplace={!isRemoved && history.value !== base.saved}
	canSave={problems.every(({ canPass }) => canPass)}
	onsave={() => (saving = askToSave())}
	onsaveas={id ? () => (dialog = 'save-as') : undefined}
	back={light
		? { to: href({ name: 'light', id: light.id }), label: light.name }
		: { to: href({ name: 'own-effects' }), label: m.own_effects_title() }}
>
	{#snippet notice()}
		{#if isRemoved}
			<p>{m.effect_editor_removed({ name: base.effect.name })}</p>
		{:else if isNewer}
			<p>{m.effect_editor_newer({ name: base.effect.name })}</p>
			{#if newer}
				<Button variant="outline" onclick={() => take(newer)}>
					{m.effect_editor_show_newer()}
				</Button>
			{/if}
		{/if}
	{/snippet}
	{#snippet preview()}
		{#if pictured && onScreen}
			<LivePicture of={pictured} {...onScreen} low label={m.effect_editor_preview()} />
		{:else if light}
			<LightPreview {light} low />
		{/if}
	{/snippet}
</EditorLayout>

<ChooseLight
	bind:open={() => dialog === 'light', (open) => opens('light', open)}
	title={m.effect_editor_light_title()}
	description={draft.isOn ? m.effect_editor_light_about() : m.effect_editor_light_only()}
	action={m.effect_editor_light_action()}
	choose={async (light) => {
		await show(light);
		lightId = light;
	}}
/>
<ConfirmDialog
	bind:open={() => dialog === 'save', (open) => opens('save', open)}
	title={m.effect_editor_save_title({ name: base.effect.name })}
	description={replaces ? m.effect_editor_save_replaces() : m.effect_editor_save_about()}
	saves
	confirm={() => save()}
>
	{#if replaces}
		<Button variant="outline" class="justify-self-start" onclick={() => (dialog = 'save-as')}>
			{m.editor_layout_save_as()}
		</Button>
		{#if isUsed}<p class="text-sm">{m.effect_editor_save_about()}</p>{/if}
	{/if}
	<UseList {use} />
</ConfirmDialog>
<NameDialog
	bind:open={() => dialog === 'save-as', (open) => opens('save-as', open)}
	title={m.effect_editor_save_as_title()}
	description={id && m.effect_editor_save_as_about({ name: base.effect.name })}
	initial={freeName(base.effect.name, taken)}
	{taken}
	{save}
/>
