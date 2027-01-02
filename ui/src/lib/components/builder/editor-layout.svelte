<!--
	The builder's page: the preview and the light on top, then the recipe's dials, or the stack beside
	the chosen layer's settings. On a phone the settings take the place of the stack.
-->
<script lang="ts">
	import ErrorText from '../error-text.svelte';
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import LayersIcon from '@lucide/svelte/icons/layers';
	import TriangleIcon from '@lucide/svelte/icons/triangle-alert';
	import { tick, untrack, type Snippet } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import { toast } from 'svelte-sonner';
	import type { History } from '$lib/builder/history.svelte';
	import * as looks from '$lib/builder/look';
	import type { Layer, Look, Param, Place, Plain, ShownEffect } from '$lib/builder/look';
	import type { Reason, Refusal } from '$lib/builder/wire';
	import NameDialog from '$lib/components/name-dialog.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import UndoRedo from '$lib/components/undo-redo.svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import type { Field } from '$lib/schema/fields';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import DialPicker from './dial-picker.svelte';
	import DraftBar from './draft-bar.svelte';
	import LayerForm, { type Shared } from './layer-form.svelte';
	import LayerList from './layer-list.svelte';
	import LayerSettings from './layer-settings.svelte';
	import OnceRead from './once-read.svelte';
	import { labelWithLayer, layerNames, settingsOf, typeName, valueAt, type Setting } from './stack';
	import type { DraftState, NodeType } from './types';

	type Part = Place['part'];
	interface Props extends Shared {
		/** What is edited. The caller keeps it, and sends it to LedFx when it changes. */
		history: History<Look>;
		/** As lights have it already, unless it is new. */
		saved?: Look;
		types: readonly NodeType[];
		mixing: NodeType;
		masks: readonly NodeType[];
		/** Why LedFx refused the last change. */
		problems?: readonly Reason[];
		preview: Snippet;
		/** slowestNode: the node that takes the most time. */
		draft: Omit<DraftState, 'isDark' | 'slowest'> & { slowestNode?: string };
		onotherlight?: () => void;
		onputback: () => void;
		onshow: () => void;
		ontestbeat: (hears: boolean) => void;
		/** While it is being saved, as what changes then would be lost. */
		busy?: boolean;
		/** Whether it is saved, in words. */
		status?: string;
		/** What there is to know or to decide about the saved one. */
		notice?: Snippet;
		canSave: boolean;
		/** Whether there is anything to save in place of the saved one. */
		canReplace: boolean;
		onsave: () => void;
		/** As a new effect, unless it is one. */
		onsaveas?: () => void;
		back: { to: string; label: string };
	}
	let {
		busy = false,
		history,
		saved,
		types,
		mixing,
		masks,
		problems = [],
		preview,
		draft,
		onotherlight,
		onputback,
		onshow,
		ontestbeat,
		status,
		notice,
		canSave,
		canReplace,
		onsave,
		onsaveas,
		back,
		...shared
	}: Props = $props();

	const ledfx = useLedFx();
	const effectName = (type: string) => ledfx.effectName(type);

	const look = $derived(history.value);
	const names = $derived(layerNames(look.layers, types, effectName));
	const typeOf = (layer: Layer) => types.find(({ id }) => id === layer.type);

	const narrow = new MediaQuery('width < 48rem');
	/** A new one is made of them. */
	let layersWanted = $state(untrack(() => !saved));
	let chosen = $state<string>();
	/** On a phone: the chosen layer's settings are in the list's place. */
	let opened = $state(false);

	const settings = $derived(
		look.layers.flatMap((layer) =>
			settingsOf(layer, { types, masks, mixing }, (type) => ledfx.effectFields(type))
		)
	);
	/**
	 * The settings that the look's dials open, each once: both ends of a follow are one control.
	 * Without any, the layers show at once.
	 */
	const shown = $derived.by(() => {
		const opened = look.dials.flatMap((dial) => {
			const place = looks.placeOfDial(look, dial);
			const setting = settings.find((each) => looks.same(each.place, place));
			if (!setting) return [];
			const label = dial.label ?? undefined;
			const field = { ...setting.field, advanced: false, ...(label && { label }) } as Field;
			return [{ ...setting, label, field }];
		});
		return opened.filter(({ id }, at) => opened.findIndex((each) => each.id === id) === at);
	});
	let choosing = $state(false);
	const showsLayers = $derived(layersWanted || shown.length === 0);
	const selected = $derived(look.layers.find(({ key }) => key === chosen) ?? look.layers[0]);
	const settingsInPlace = $derived(narrow.current && opened && !!selected);

	/** Each reason at its layer, also those that name a dial. */
	const placed = $derived(
		problems.map((problem) => {
			const dial = look.dials.find(({ id }) => id === problem.dial);
			const place = problem.place ?? (dial && looks.placeOfDial(look, dial));
			return { ...problem, place };
		})
	);
	const isAt = (one: Partial<Refusal> | undefined, { key, part, name, setting }: Place) =>
		one?.key === key && one.part === part && one.name === name && one.setting === setting;
	const refused = $derived(new Set(placed.flatMap(({ place }) => place?.key ?? [])));
	const first = $derived(placed.find(({ place }) => place)?.place);
	/** Of a single layer everybody knows it. */
	const slowest = $derived(
		draft.slowestNode && look.layers.length > 1
			? looks.keyOfNode(look, draft.slowestNode)
			: undefined
	);
	const shownDraft = $derived({
		...draft,
		slowest: slowest && names.get(slowest),
		isDark: look.layers.every(({ hidden }) => hidden)
	});

	const isPlain = (value: unknown) => typeof value !== 'object' || value === null;

	/**
	 * Dragging a slider is one step: changes of one number, or of one end of a follow, join until the
	 * pointer is let go or the focus moves.
	 */
	function groupOf(id: string, was: Param | undefined, next: Param): string | undefined {
		if (typeof next === 'number') return id;
		if (was === undefined || !looks.isFollow(was) || !looks.isFollow(next)) return undefined;
		const changed = (['follow', 'from', 'to', 'riseMs', 'fallMs'] as const).filter(
			(each) => was[each] !== next[each]
		);
		return `${id}.${changed.join()}`;
	}

	/** The look with one setting of a layer at a new value. */
	function written(layer: Layer, part: Part, field: Field, value: Param): Look {
		const place = { key: layer.key, part, name: field.key } as Place;
		if (isPlain(value)) return looks.setPlain(look, place, value as Plain);
		const was = valueAt(layer, part, field.key);
		// What was left out is at the schema's default: that is what to go back to.
		const from =
			was === undefined && field.default !== undefined
				? looks.setParam(look, place, field.default as Param)
				: look;
		if (looks.isFormula(value)) return looks.setFormula(from, place, value.formula);
		if (looks.isFollow(value) && (was === undefined || !looks.isFollow(was))) {
			return looks.follow(from, place, value.follow, value.from, value.to);
		}
		return looks.setParam(from, place, value);
	}

	const nameOf = (layer: Layer, part: Part, { label }: Field) =>
		labelWithLayer(label, names.get(layer.key)!, part === 'mask');

	function set(
		layer: Layer,
		part: Part,
		field: Field,
		value: Param,
		what = nameOf(layer, part, field)
	) {
		const id = `${layer.key}.${part}.${field.key}`;
		history.change(written(layer, part, field, value), {
			what,
			group: groupOf(id, valueAt(layer, part, field.key), value)
		});
	}

	/**
	 * by: the setting of it that changed, or the name of the effect or preset that was chosen. called: what a
	 * light calls that setting.
	 */
	function setEffect(
		layer: Layer,
		part: 'params' | 'mask',
		effect: ShownEffect,
		by: Field | string,
		called?: string
	) {
		const next = looks.setEffect(look, layer.key, part, effect);
		if (typeof by === 'string') {
			commit(next, m.editor_layout_change_choose({ name: by }));
			return;
		}
		const isNumber = typeof effect.config?.[by.key] === 'number';
		history.change(next, {
			what: called ?? nameOf(layer, part, by),
			group: isNumber ? `${layer.key}.${part}.effect.${by.key}` : undefined
		});
	}

	/** A setting that a light shows too, as if it were changed at its layer. */
	function turn({ layer, place, field, label }: Setting, value: Param) {
		const { part } = place;
		const shows = part === 'params' ? layer.effect : layer.mask?.effect;
		if (part === 'layer' || place.setting === undefined || !shows) {
			set(layer, part, field, value, label);
			return;
		}
		const config = { ...shows.config, [place.setting]: value };
		setEffect(layer, part, { ...shows, config }, field, label);
	}

	function stop(layer: Layer, part: Part, field: Field) {
		const place = { key: layer.key, part, name: field.key } as Place;
		const was = valueAt(layer, part, field.key);
		// A formula that came with no value before it goes back to the schema's default.
		const bare =
			was !== undefined && looks.isFormula(was) && (was.value ?? undefined) === undefined;
		const next = bare
			? looks.unsetParam(look, place)
			: looks.unfollow(look, place, field.kind === 'slider' ? field.step : undefined);
		commit(next, m.editor_layout_change_stop({ name: names.get(layer.key)! }));
	}

	const commit = (next: Look, what: string) => history.change(next, { what });

	async function focus(selector: string) {
		await tick();
		root?.querySelector<HTMLElement>(selector)?.focus();
	}
	function select(key: string) {
		chosen = key;
		opened = true;
		if (narrow.current) void focus('[data-layer-title]');
	}
	function closeSettings() {
		opened = false;
		void focus(`[data-key="${CSS.escape(selected!.key)}"] [data-part="name"]`);
	}
	function add(type: string) {
		// One of LedFx's effects lights the whole light, so the layers below would be gone.
		const covers = type === looks.EFFECT && look.layers.length > 0;
		const layer = { ...looks.newLayer(type), ...(covers && { mode: 'lighten' }) };
		const name = types.find(({ id }) => id === type)?.name;
		const what = name ? m.editor_layout_change_add({ name }) : m.editor_layout_change_add_unnamed();
		commit(looks.add(look, layer), what);
		select(layer.key);
	}
	function remove(key: string, name: string) {
		const before = look;
		commit(looks.remove(look, key), m.editor_layout_change_remove({ name }));
		toast(m.editor_layout_removed({ name }), {
			action: {
				label: m.action_undo(),
				// Also after other changes: the layer goes back where it was, and they stay.
				onClick: () => {
					if (busy) return;
					commit(
						looks.restore(history.value, before, key),
						m.editor_layout_change_restore({ name })
					);
				}
			}
		});
	}

	/** The layer that is being given a name. */
	let renaming = $state<{ key: string; name: string }>();
	let naming = $state(false);
	function rename(key: string) {
		renaming = { key, name: names.get(key) ?? m.stack_layer() };
		naming = true;
	}
	const typeNameAt = (key: string) => {
		const layer = look.layers.find((each) => each.key === key);
		return layer ? typeName(layer, types, effectName) : m.stack_layer();
	};

	let said = $state('');
	function undo() {
		const what = history.undoes;
		history.undo();
		if (what) said = m.editor_layout_undone({ what });
	}
	function redo() {
		const what = history.redoes;
		history.redo();
		if (what) said = m.editor_layout_done_again({ what });
	}

	const undoes = $derived(history.undoes && m.editor_layout_undo_what({ what: history.undoes }));
	const redoes = $derived(history.redoes && m.editor_layout_redo_what({ what: history.redoes }));

	let root = $state<HTMLElement>();
	/** How much the part that stays on top covers, so that nothing with the focus hides under it. */
	let covered = $state(0);
	$effect(() => {
		document.documentElement.style.scrollPaddingTop = `${covered}px`;
		return () => void (document.documentElement.style.scrollPaddingTop = '');
	});
</script>

{#snippet dials()}
	<div class="grid gap-1">
		<Button variant="outline" class="h-10 justify-self-start" onclick={() => (choosing = true)}>
			{m.editor_layout_dials()}
		</Button>
		{#if shown.length === 0}
			<p class="text-sm text-muted-foreground">{m.editor_layout_no_dials()}</p>
		{/if}
	</div>
{/snippet}

<svelte:window onpointerup={() => history.settle()} />

<div bind:this={root} inert={busy} onfocusout={() => history.settle()}>
	<PageHeader {back} title={look.name} summary={status}>
		<UndoRedo
			canUndo={history.canUndo}
			canRedo={history.canRedo}
			{undoes}
			{redoes}
			{undo}
			{redo}
			{busy}
		/>
		{#if onsaveas}
			<Button variant="outline" class="h-10 md:h-9" disabled={!canSave} onclick={onsaveas}>
				{m.editor_layout_save_as()}
			</Button>
		{/if}
		<Button class="h-10 md:h-9" disabled={!canSave || !canReplace} onclick={onsave}>
			{m.action_save()}
		</Button>
	</PageHeader>
	<p role="status" class="sr-only">{said}</p>
	<div role="status" class="mb-4 flex flex-wrap items-center gap-3 text-sm empty:hidden">
		{@render notice?.()}
	</div>

	<div
		bind:clientHeight={covered}
		data-on-top
		class="sticky top-0 z-10 -mx-4 grid grid-cols-1 gap-2 border-b bg-background px-4 pt-1 pb-3 md:mx-0 md:px-0"
	>
		{@render preview()}
		<DraftBar
			draft={shownDraft}
			layers={[...names.values()]}
			{onotherlight}
			{onputback}
			{onshow}
			{ontestbeat}
		/>
		{#if first}
			<Button
				variant="ghost"
				class="h-10 justify-start text-destructive md:h-8"
				onclick={() => {
					layersWanted = true;
					select(first.key);
				}}
			>
				<TriangleIcon />
				{m.editor_layout_problems({ count: problems.length })}
			</Button>
		{/if}
	</div>
	{#each placed.filter(({ place }) => !place) as problem, i (i)}
		<ErrorText message={problem.message} class="pt-3" />
	{/each}

	{#if !showsLayers}
		<div class="mt-4 grid max-w-xl gap-4">
			<div class="grid gap-4 panel p-4">
				{#each shown as setting (setting.id)}
					{const { layer, place, field } = $derived(setting)}
					{const { part } = $derived(place)}
					{const value = $derived(valueAt(layer, part, place.name, place.setting))}
					<LayerForm
						{...shared}
						fields={[field]}
						values={value === undefined ? {} : { [field.key]: value }}
						errors={Object.fromEntries(
							placed.flatMap((problem) =>
								isAt(problem.place, place) ? [[field.key, { message: problem.message }]] : []
							)
						)}
						formulas={false}
						onchange={(_, next) => turn(setting, next)}
						onstop={() => stop(layer, part, field)}
					/>
				{/each}
			</div>
			<Button
				variant="outline"
				class="h-10 justify-self-start"
				data-show-layers
				onclick={() => {
					layersWanted = true;
					void focus('[data-part="name"]');
				}}
			>
				<LayersIcon />{m.editor_layout_show_layers()}
			</Button>
			{@render dials()}
		</div>
	{:else}
		<div class="mt-4 grid items-start gap-4 md:grid-cols-[18rem_minmax(0,1fr)]">
			{#if !settingsInPlace}
				<div class="grid gap-3">
					<LayerList
						layers={look.layers}
						{names}
						{types}
						selected={narrow.current ? undefined : selected?.key}
						{refused}
						onselect={select}
						onadd={add}
						onhide={(key, hidden) =>
							commit(
								looks.setHidden(look, key, hidden),
								(hidden ? m.editor_layout_change_hide : m.editor_layout_change_show)({
									name: names.get(key)!
								})
							)}
						onmove={(key, by) =>
							commit(
								looks.move(look, key, by),
								m.editor_layout_change_move({ name: names.get(key)! })
							)}
						onduplicate={(key) =>
							commit(
								looks.duplicate(look, key),
								m.editor_layout_change_duplicate({ name: names.get(key)! })
							)}
						onremove={remove}
						onrename={rename}
					/>
					{#if shown.length > 0}
						<Button
							variant="ghost"
							class="h-10 justify-self-start text-muted-foreground"
							onclick={() => {
								layersWanted = false;
								void focus('[data-show-layers]');
							}}
						>
							{m.editor_layout_fewer()}
						</Button>
					{/if}
					{#if look.layers.length > 0}{@render dials()}{/if}
				</div>
			{/if}
			{#if selected && (!narrow.current || settingsInPlace)}
				<section
					class="grid gap-4 panel p-4"
					aria-label={m.editor_layout_settings({ name: names.get(selected.key)! })}
				>
					<div class="flex items-center gap-2">
						{#if narrow.current}
							<Button variant="ghost" class="-ml-2 h-10" onclick={closeSettings}>
								<ChevronLeftIcon />{m.editor_layout_layers()}
							</Button>
						{/if}
						<h2 data-layer-title tabindex="-1" class="truncate font-semibold">
							{names.get(selected.key)}
						</h2>
					</div>
					{#key selected.key}
						<OnceRead effects={[selected.effect, selected.mask?.effect]}>
							<LayerSettings
								{...shared}
								layer={selected}
								type={typeOf(selected)}
								{mixing}
								{masks}
								problems={placed.filter(({ place }) => place?.key === selected.key)}
								compact={narrow.current}
								onset={(part, field, value) => set(selected, part, field, value)}
								onstop={(part, field) => stop(selected, part, field)}
								oneffect={(part, effect, by) => setEffect(selected, part, effect, by)}
								onmask={(type) =>
									commit(
										looks.setMask(look, selected.key, type ? looks.newMask(type) : undefined),
										m.editor_layout_change_mask({ name: names.get(selected.key)! })
									)}
								oninvert={(invert) =>
									commit(
										looks.setInvertMask(look, selected.key, invert),
										m.editor_layout_change_invert({ name: names.get(selected.key)! })
									)}
							/>
						</OnceRead>
					{/key}
				</section>
			{/if}
		</div>
	{/if}
</div>

<DialPicker
	bind:open={choosing}
	{look}
	{saved}
	{settings}
	{names}
	onchoose={(next) => {
		layersWanted = showsLayers; // the first of them would otherwise close the layers
		commit(next, m.editor_layout_change_dials());
	}}
/>
{#if renaming}
	<NameDialog
		bind:open={naming}
		title={m.action_rename_name({ name: renaming.name })}
		description={m.editor_layout_rename_about({ type: typeNameAt(renaming.key) })}
		initial={look.layers.find((layer) => layer.key === renaming?.key)?.name ?? ''}
		optional
		maxlength={64}
		save={async (next) =>
			commit(
				looks.renameLayer(look, renaming!.key, next),
				m.editor_layout_change_rename({ name: renaming!.name })
			)}
		onclosed={() => {
			const { key } = renaming!;
			renaming = undefined;
			void focus(`[data-key="${CSS.escape(key)}"] [data-part="menu"]`);
		}}
	/>
{/if}
