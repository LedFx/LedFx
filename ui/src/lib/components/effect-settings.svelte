<!-- The settings of a light's running effect. Make a new one ({#key}) for another effect. -->
<script lang="ts">
	import { untrack } from 'svelte';
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import CopyIcon from '@lucide/svelte/icons/copy';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import { toast } from 'svelte-sonner';
	import { ApiError } from '$lib/api/errors';
	import type { Effect, Virtual, VirtualId } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { rowsOf } from '$lib/layout/layout';
	import { m } from '$lib/paraglide/messages.js';
	import { makePart, partOf, takesLight } from '$lib/parts';
	import { goTo, href } from '$lib/router.svelte';
	import type { Field } from '$lib/schema/fields';
	import { attempt } from '$lib/state/attempt';
	import { Draft } from '$lib/state/draft.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import CopyEffect from './copy-effect.svelte';
	import OwnEffect from './own-effect.svelte';
	import PartRow from './part-row.svelte';
	import PresetPicker from './preset-picker.svelte';
	import SchemaForm from './schema-form/schema-form.svelte';

	interface Props {
		light: Virtual;
		effect: Effect;
		/** Opens a part in place: what another light shows here. */
		onopen?: (key: string) => void;
	}
	let { light, effect, onopen }: Props = $props();
	const ledfx = useLedFx();

	const type = untrack(() => effect.type);
	let copying = $state(false);
	const info = $derived(ledfx.effectType(effect.type));
	const own = $derived(ledfx.savedEffects.find(({ id }) => id === effect.type));
	const fields = $derived(ledfx.effectFields(effect.type));

	// LedFx refuses a change that is meant for an effect that has ended since.
	const draft = new Draft(async (changes) => {
		try {
			await ledfx.api.updateEffect(light.id, type, changes);
		} catch (error) {
			if (!(error instanceof ApiError) || error.status !== 409) throw error;
			await ledfx.refresh('lights');
			if (ledfx.virtual(light.id)?.effect?.type === type) throw error;
			// The settings of this effect go from the page with it, so the reason can't be beside them.
			const now = ledfx.virtual(light.id)?.effect;
			toast.warning(
				now
					? m.effect_settings_not_made({ light: light.name, effect: ledfx.effectName(now.type) })
					: m.effect_settings_not_made_none({ light: light.name })
			);
		}
	});
	const values = $derived(draft.over(effect.config));

	/** Opens the light that is shown for a part, once LedFx has it. If LedFx refuses it, it says why. */
	async function open(key: string) {
		const chosen = values[key];
		await draft.settled();
		if (values[key] !== chosen) return;
		if (onopen) onopen(key);
		else goTo({ name: 'light', id: chosen as VirtualId });
	}
	/** An effect can't show the light that it runs on. One that names it all the same says so. */
	const sources = $derived({
		...ledfx.sources,
		virtuals: ledfx.sources.virtuals?.filter(({ value }) => value !== light.id)
	});

	let making = $state(false);
	/** Makes a light for a setting that has none, and opens it, as it has no effect yet. */
	async function make(field: Field) {
		making = true;
		await attempt(m.effect_settings_make_failed(), async () => {
			const before = values[field.key];
			const made = await makePart(ledfx, light, field);
			if (values[field.key] !== before) return; // another was chosen meanwhile
			draft.set(field.key, made);
			await open(field.key);
		});
		making = false;
	}

	/** A matrix that somebody added by hand is a strip to LedFx until its LEDs are placed. */
	const lacksRows = $derived(
		info?.usesRows && rowsOf(light) === 1 && light.config.mapping !== 'copy'
	);
</script>

<div class="mb-1 flex items-center justify-between gap-2">
	<h2 class="truncate font-semibold">{ledfx.effectName(effect.type)}</h2>
	{#if light.active && ledfx.lights.some(({ id }) => id !== light.id)}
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

{#if own && info}
	<OwnEffect {light} effect={own} settled={() => draft.settled()} />
{/if}
{#if info}
	{#if info.summary}<p class="mb-3 text-sm text-muted-foreground">{info.summary}</p>{/if}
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
	<div class="mb-4 border-b pb-4">
		<PresetPicker
			light={light.id}
			type={effect.type}
			settled={() => draft.settled()}
			onapplied={() => draft.clearErrors()}
		/>
	</div>
	<SchemaForm
		{fields}
		{sources}
		{values}
		errors={draft.errors}
		onchange={(key, value) => draft.set(key, value)}
		helpInSight={(field) => takesLight(field) && !partOf(ledfx, light, field, values[field.key])}
	>
		{#snippet wrap(field, row)}
			{const part = $derived(partOf(ledfx, light, field, values[field.key]))}
			{@render row()}
			{#if part}
				<PartRow {part} onopen={onopen && open} />
			{:else if field.madeForItIcon}
				<Button
					variant="outline"
					class="justify-self-start"
					disabled={making}
					onclick={() => make(field)}
				>
					<PlusIcon />{m.effect_settings_make()}
					<span class="sr-only">{m.effect_settings_make_for({ part: field.label })}</span>
				</Button>
			{/if}
		{/snippet}
	</SchemaForm>
{:else}
	<p class="text-sm text-muted-foreground">
		{m.effect_settings_unknown({ type: effect.type })}
	</p>
{/if}

<CopyEffect bind:open={copying} {light} {effect} />
