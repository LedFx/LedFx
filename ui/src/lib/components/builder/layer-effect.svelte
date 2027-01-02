<!-- The effect of LedFx that a layer or its mask shows: which one, its presets and its settings. -->
<script lang="ts">
	import { tick } from 'svelte';
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import { same, type ShownEffect } from '$lib/builder/look';
	import EffectPicker from '$lib/components/effect-picker.svelte';
	import EffectPicture from '$lib/components/effect-picture.svelte';
	import PresetTiles from '$lib/components/preset-tiles.svelte';
	import SchemaForm from '$lib/components/schema-form/schema-form.svelte';
	import { m } from '$lib/paraglide/messages.js';
	import type { Field } from '$lib/schema/fields';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	interface Props {
		/** None: it is still to be chosen. */
		shown?: ShownEffect;
		/** By the settings of the effect. */
		errors?: Readonly<Record<string, string>>;
		/** by: the setting that changed, or the name of the effect or preset that was chosen. */
		onchange: (shown: ShownEffect, by: Field | string) => void;
	}
	let { shown, errors, onchange }: Props = $props();
	const ledfx = useLedFx();

	let choosing = $state(false);
	/** What the list was opened from, or nothing. */
	let from = $state.raw<ShownEffect>();
	const effects = $derived(ledfx.effectTypes.filter(({ usableAsLayer }) => usableAsLayer));
	const isKnown = $derived(!!shown && !!ledfx.effectType(shown.type));
	const fields = $derived(shown ? ledfx.effectFields(shown.type) : []);
	const reader = $derived(isKnown ? ledfx.presetsOf(shown!.type) : undefined);
	const presets = $derived(reader?.list ?? []);
	const values = $derived({
		...Object.fromEntries(fields.map((field) => [field.key, field.default])),
		...shown?.config
	});
	const current = $derived(
		presets.find(({ effect: { config } }) =>
			fields.every(({ key }) => !(key in config) || same(config[key], values[key]))
		)
	);

	let root = $state<HTMLElement>();
	/** How often the two took each other's place. */
	let turns = 0;
	/** What had the focus goes when one of the two takes the place of the other. */
	async function turnTo(chooses: boolean) {
		turns += 1;
		from = shown;
		choosing = chooses;
		await tick();
		root?.querySelector<HTMLElement>(chooses ? 'h3' : '[data-effect]')?.focus();
	}
	/** The list stays until the presets are there: coming later, they would move the settings. */
	async function choose(type: string) {
		from = shown;
		choosing = true;
		if (type !== shown?.type) onchange({ type, config: {} }, ledfx.effectName(type));
		const turnsBefore = turns;
		await ledfx.presetsOf(type).prepare();
		// Or another one was chosen meanwhile, or somebody went back and maybe opened the list again.
		if (shown?.type === type && turns === turnsBefore) await turnTo(false);
	}
</script>

<div bind:this={root} class="grid gap-4">
	{#if !shown || choosing}
		{#if shown && from}
			<button
				type="button"
				aria-label={m.light_page_back({ name: ledfx.effectName(from.type) })}
				class="-ml-1 inline-flex min-h-10 min-w-0 items-center gap-1 justify-self-start text-sm text-muted-foreground hover:text-foreground"
				onclick={() => turnTo(false)}
			>
				<ChevronLeftIcon class="size-4 shrink-0" aria-hidden="true" />
				<span class="truncate">{ledfx.effectName(from.type)}</span>
			</button>
		{/if}
		<div>
			<h3 tabindex="-1" class="mb-3 font-medium outline-none">{m.part_row_choose()}</h3>
			<EffectPicker {effects} current={shown?.type} onchoose={choose} />
		</div>
	{:else}
		<button
			type="button"
			data-effect
			class="flex min-w-0 items-center gap-3 rounded-md border p-2 text-left text-sm hover:border-ring"
			onclick={() => turnTo(true)}
		>
			<span class="w-19 shrink-0" aria-hidden="true">
				<EffectPicture type={shown.type} class="rounded-sm" />
			</span>
			<span class="min-w-0 flex-1 truncate">{ledfx.effectName(shown.type)}</span>
			<span class="flex shrink-0 items-center gap-1 text-muted-foreground">
				{m.action_change()}<ChevronRightIcon class="size-4" aria-hidden="true" />
			</span>
		</button>
		{#if reader && !reader.isRead}
			<!-- Nothing yet: the presets would push the settings down. -->
		{:else if isKnown}
			{#if presets.length > 0}
				<!-- No region: the mask of the layer may have presets too. -->
				<div role="group" aria-label={m.shared_presets()}>
					<h3 class="mb-2 text-sm text-muted-foreground">{m.shared_presets()}</h3>
					<PresetTiles
						type={shown.type}
						{presets}
						{current}
						onchoose={({ name, effect }) =>
							onchange({ type: shown.type, config: { ...effect.config } }, name)}
					/>
				</div>
			{/if}
			<SchemaForm
				{fields}
				{values}
				{errors}
				sources={ledfx.sources}
				onchange={(key, value) =>
					onchange(
						{ type: shown.type, config: { ...shown.config, [key]: value } },
						fields.find((field) => field.key === key)!
					)}
			/>
		{:else}
			<p class="text-sm text-muted-foreground">
				{m.effect_settings_unknown({ type: shown.type })}
			</p>
		{/if}
	{/if}
</div>
