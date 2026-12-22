<!-- Asks before a saved colour or gradient is removed, with what uses it. -->
<script lang="ts">
	import type { Swatch, SwatchKind, SwatchUse } from '$lib/api/types';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import ConfirmDialog from './confirm-dialog.svelte';
	import SwatchUseList from './swatch-use.svelte';

	interface Props {
		open: boolean;
		kind: SwatchKind;
		swatch: Swatch;
		/** From a setting that holds its id: the setting takes the look itself, or the id again. */
		hold?: (isHeld: boolean) => unknown;
	}
	let { open = $bindable(), kind, swatch, hold }: Props = $props();
	const ledfx = useLedFx();
	// Not the swatch itself: each reading of the store would ask again.
	const id = $derived(swatch.id);

	let use = $state.raw<SwatchUse>();
	let asking = $state(false);
	$effect(() => {
		if (!open) return;
		use = undefined;
		asking = true;
		// Without an answer it can still be tried: LedFx removes none that is in use.
		ledfx.api
			.swatchUse(kind, id)
			.then(
				(answer) => (use = answer),
				() => {}
			)
			.finally(() => (asking = false));
	});

	const isUsed = $derived.by(() => {
		if (!use) return false;
		const { lights, ...others } = use;
		// The light of the setting that asks lets go of it.
		const own = hold ? 1 : 0;
		return lights.length > own || Object.values(others).some(({ length }) => length > 0);
	});

	async function remove() {
		const setting = hold; // it is none any more once it has let go
		await setting?.(false);
		try {
			await ledfx.api.removeSwatch(kind, id);
		} catch (error) {
			await setting?.(true); // another setting of the same light has it too
			throw error;
		}
	}
</script>

<ConfirmDialog
	bind:open
	title={m.remove_title({ name: swatch.name })}
	description={isUsed
		? m.swatch_remove_in_use()
		: hold
			? m.swatch_remove_kept()
			: m.swatch_remove_gone()}
	canConfirm={!asking && !isUsed}
	confirm={remove}
>
	{#if use && isUsed}<SwatchUseList {use} />{/if}
</ConfirmDialog>
