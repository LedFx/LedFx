<!-- The way from a Blender to an effect of one's own, which can mix more than three. The Blender stays. -->
<script lang="ts">
	import LayersIcon from '@lucide/svelte/icons/layers';
	import type { Effect, Virtual } from '$lib/api/types';
	import { askFor } from '$lib/builder/asked';
	import { layersOf } from '$lib/builder/from-blender';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	interface Props {
		light: Virtual;
		effect: Effect;
		/** Resolves when LedFx has every change that was made. */
		settled: () => Promise<void>;
	}
	let { light, effect, settled }: Props = $props();
	const ledfx = useLedFx();

	/** Such as another light: an effect of one's own can run on any, so also on that one. */
	const noLayer = $derived(
		Object.values(effect.parts ?? {}).find(
			(part) => part && !ledfx.effectType(part.type)?.usableAsLayer
		)
	);
	const labels = $derived(ledfx.effectType(effect.type)?.parts ?? []);
	const nameOf = (part: string) => labels.find(({ key }) => key === part)?.label ?? part;
	const hasGradient = (type: string) =>
		ledfx.effectFields(type).some(({ key }) => key === 'gradient');
	const layers = $derived(layersOf(effect, m.effect_editor_new(), nameOf, hasGradient));
	let button = $state<HTMLElement | null>(null);
	async function open() {
		await settled();
		if (!button?.isConnected) return;
		askFor(light.id, undefined, layers);
		goTo({ name: 'effect-editor', id: light.id });
	}
</script>

{#if noLayer}
	<p class="mb-4 text-sm text-muted-foreground">
		{m.turn_into_layers_not({ effect: ledfx.effectName(noLayer.type) })}
	</p>
{:else if layers}
	<Button bind:ref={button} variant="outline" class="mb-4" onclick={open}>
		<LayersIcon />{m.turn_into_layers()}
	</Button>
{/if}
