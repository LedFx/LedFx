<!-- What can be done with an effect of one's own from a light that runs it. -->
<script lang="ts">
	import LayersIcon from '@lucide/svelte/icons/layers';
	import type { SavedEffect, Use, Virtual } from '$lib/api/types';
	import { askFor } from '$lib/builder/asked';
	import type { Look } from '$lib/builder/look';
	import { lookOn } from '$lib/builder/on-light';
	import { toDefinition } from '$lib/builder/wire';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, href, type Address } from '$lib/router.svelte';
	import { attempt } from '$lib/state/attempt';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import ConfirmDialog from './confirm-dialog.svelte';
	import UseList from './use-list.svelte';

	interface Props {
		light: Virtual;
		effect: SavedEffect;
		/** Resolves when LedFx has every change that was made. */
		settled: () => Promise<void>;
	}
	let { light, effect, settled }: Props = $props();
	const ledfx = useLedFx();

	const looks = $derived(lookOn(effect, light, ledfx.effectFields(effect.id)));
	const differs = $derived(!!looks && looks.now !== looks.saved);

	const editor = $derived<Address>({ name: 'effect-editor', id: light.id, effect: effect.id });
	async function open(event: MouseEvent & { currentTarget: EventTarget & Element }) {
		// With one of these it opens elsewhere.
		if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
		event.preventDefault();
		const link = event.currentTarget;
		// The editor begins with the settings of the light, so with the last change of them too.
		await settled();
		if (!link.isConnected) return;
		askFor(light.id, effect.id);
		goTo(editor);
	}

	let asking = $state(false);
	/** What the question is about, whatever the light is set to meanwhile. */
	let kept = $state.raw<Look>();
	let use = $state.raw<Partial<Use>>({});
	const ask = () =>
		attempt(m.own_effect_not_kept(), async () => {
			await settled();
			const { lights, scenes } = await ledfx.api.savedEffectUse(effect.id);
			use = { lights: lights.filter((id) => id !== light.id), scenes };
			kept = looks?.now;
			asking = !!kept;
		});
</script>

{#if looks}
	<div class="mb-4 flex flex-wrap gap-2">
		<Button variant="outline" href={href(editor)} onclick={open}>
			<LayersIcon />{m.own_effect_layers()}
		</Button>
		{#if differs}
			<Button variant="ghost" onclick={ask}>{m.own_effect_keep()}</Button>
		{/if}
	</div>
	<ConfirmDialog
		bind:open={asking}
		title={m.own_effect_keep_title({ name: effect.name })}
		description={m.own_effect_keep_about()}
		action={m.own_effect_keep_action()}
		variant="default"
		confirm={() => ledfx.api.changeSavedEffect(effect, { definition: toDefinition(kept!) })}
	>
		<UseList {use} />
	</ConfirmDialog>
{/if}
