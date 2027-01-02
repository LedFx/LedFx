<!-- Waits for the presets of what it shows at first: coming later, they would move what is below them. -->
<script lang="ts">
	import { untrack, type Snippet } from 'svelte';
	import type { ShownEffect } from '$lib/builder/look';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	interface Props {
		effects: readonly (ShownEffect | undefined)[];
		children: Snippet;
	}
	let { effects, children }: Props = $props();
	const ledfx = useLedFx();
	const first = untrack(() =>
		effects.flatMap((effect) =>
			effect && ledfx.effectType(effect.type) ? [ledfx.presetsOf(effect.type)] : []
		)
	);
</script>

{#if first.every(({ isRead }) => isRead)}{@render children()}{/if}
