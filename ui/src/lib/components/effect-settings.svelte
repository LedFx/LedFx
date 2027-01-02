<!--
	The settings of an effect that runs, on a light or as a part of the effect there. Make a new one
	({#key}) for another effect.
-->
<script lang="ts">
	import { untrack } from 'svelte';
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import CopyIcon from '@lucide/svelte/icons/copy';
	import { toast } from 'svelte-sonner';
	import { ApiError, isGone } from '$lib/api/errors';
	import type { Effect, Virtual } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { rowsOf } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import { ownParts, partFrom, takesLight, type Part } from '$lib/parts';
	import { href } from '$lib/router.svelte';
	import { Draft } from '$lib/state/draft.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import CopyEffect from './copy-effect.svelte';
	import HelpTip from './schema-form/help-tip.svelte';
	import OwnEffect from './own-effect.svelte';
	import PartRow from './part-row.svelte';
	import PresetPicker from './preset-picker.svelte';
	import TurnIntoLayers from './turn-into-layers.svelte';
	import { BLENDER } from '$lib/builder/from-blender';
	import SchemaForm from './schema-form/schema-form.svelte';

	interface Props {
		light: Virtual;
		effect: Effect;
		/** The one of the light's effect that this is, if the effect runs it itself. */
		part?: Pick<Part, 'key' | 'label'>;
		/** Opens a part of this effect in place. */
		onopen?: (key: string) => void;
	}
	let { light, effect, part: own, onopen }: Props = $props();
	const ledfx = useLedFx();

	const type = untrack(() => effect.type);
	let copying = $state(false);
	const info = $derived(ledfx.effectType(effect.type));
	const saved = $derived(ledfx.savedEffects.find(({ id }) => id === effect.type));
	const fields = $derived(ledfx.effectFields(effect.type));
	/** Those that this effect runs itself. */
	const parts = $derived(own ? [] : ownParts(ledfx, light));
	const place = $derived({ light: light.id, part: own?.key });

	// LedFx refuses a change that is meant for an effect that has ended since.
	const draft = new Draft(async (changes) => {
		try {
			await ledfx.api.updateEffect(place, type, changes);
		} catch (error) {
			// Gone: the light runs another effect, which has no such part.
			const noPart = isGone(error);
			if (!noPart && !(error instanceof ApiError && error.status === 409)) throw error;
			await ledfx.refresh('lights');
			const now = ledfx.effectAt(noPart ? { light: light.id } : place);
			if (now?.type === type) throw error;
			// The settings of this effect go from the page with it, so the reason can't be beside them.
			const name = noPart || !own ? light.name : own.label;
			toast.warning(
				now
					? m.effect_settings_not_made({ light: name, effect: ledfx.effectName(now.type) })
					: m.effect_settings_not_made_none({ light: name })
			);
		}
	});
	const values = $derived(draft.over(effect.config));

	/** Resolves when LedFx has every edit. */
	const settled = () => draft.settled();

	/** Opens a part, once LedFx has the light that was chosen for it. If LedFx refuses it, it says why. */
	async function open(key: string) {
		const chosen = values[key];
		await draft.settled();
		if (values[key] === chosen) onopen?.(key);
	}
	/** An effect can't show the light that it runs on. One that names it all the same says so. */
	const sources = $derived({
		...ledfx.sources,
		virtuals: ledfx.sources.virtuals?.filter(({ value }) => value !== light.id)
	});

	/** A matrix that somebody added by hand is a strip to LedFx until its LEDs are placed. */
	const lacksRows = $derived(
		info?.usesRows && rowsOf(light) === 1 && light.config.mapping !== 'copy'
	);
</script>

<div class="mb-1 flex items-center justify-between gap-2">
	<h2 class="truncate font-semibold">{ledfx.effectName(effect.type)}</h2>
	{#if !own && light.active && ledfx.virtuals.some(({ id }) => id !== light.id)}
		<Button
			variant="ghost"
			size="sm"
			class="-my-1 -mr-2 text-muted-foreground"
			onclick={() => (copying = true)}
		>
			<CopyIcon />{m.effect_settings_copy_to()}
		</Button>
	{/if}
</div>

{#if saved && info && !own}
	<OwnEffect {light} effect={saved} {settled} />
{/if}
{#if info}
	{#if info.summary}<p class="mb-3 text-sm text-muted-foreground">{info.summary}</p>{/if}
	{#if effect.type === BLENDER && !own}<TurnIntoLayers {light} {effect} {settled} />{/if}
	{#if lacksRows}
		<p class="mb-3 text-sm">
			<ParaglideMessage message={m.effect_settings_one_row}>
				{#snippet link({ children })}
					<a href={href({ name: 'light-layout', id: light.id })} class="text-link">
						{@render children?.()}
					</a>
				{/snippet}
			</ParaglideMessage>
		</p>
	{/if}
	{#if !info.onlyAsPart}
		<div class="mb-4 border-b pb-4">
			<PresetPicker {place} type={effect.type} {settled} onapplied={() => draft.clearErrors()} />
		</div>
	{/if}
	{#if parts.length > 0}
		<div class="mb-4 grid gap-4 border-b pb-4">
			{#each parts as part (part.key)}
				<div class="grid gap-1.5">
					<div class="flex items-center">
						<h3 class="text-sm">{part.label}</h3>
						{#if part.effect}<HelpTip label={part.label} text={part.help ?? ''} />{/if}
					</div>
					{#if !part.effect}<p class="text-sm text-muted-foreground">{part.help}</p>{/if}
					<PartRow {part} onopen={onopen && open} />
				</div>
			{/each}
		</div>
	{/if}
	<SchemaForm
		{fields}
		{sources}
		{values}
		errors={draft.errors}
		past={draft.past}
		onchange={(key, value) => draft.set(key, value)}
		helpInSight={(field) => takesLight(field) && !partFrom(ledfx, light, field, values[field.key])}
	>
		{#snippet wrap(field, row)}
			{const part = $derived(partFrom(ledfx, light, field, values[field.key]))}
			{@render row()}
			{#if part}
				<PartRow {part} onopen={onopen && open} />
			{/if}
		{/snippet}
	</SchemaForm>
{:else}
	<p class="text-sm text-muted-foreground">
		{m.effect_settings_unknown({ type: effect.type })}
	</p>
{/if}

<CopyEffect bind:open={copying} {light} {effect} />
