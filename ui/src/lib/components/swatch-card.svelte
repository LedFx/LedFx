<!-- A colour or gradient of your own. Press it to change its look. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import type { Swatch, SwatchKind, SwatchUse } from '$lib/api/types';
	import * as DropdownMenu from '$lib/components/ui/dropdown-menu';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { byName, listed } from '$lib/text';
	import ConfirmDialog from './confirm-dialog.svelte';
	import NameDialog from './name-dialog.svelte';
	import { backgroundOf, lightsWith } from './schema-form/palette';
	import StartCard from './start-card.svelte';
	import SwatchDialog from './swatch-dialog.svelte';
	import SwatchUseList from './swatch-use.svelte';

	let { kind, swatch }: { kind: SwatchKind; swatch: Swatch } = $props();
	const ledfx = useLedFx();

	let changing = $state(false);
	let renaming = $state(false);
	let removing = $state(false);
	const lights = $derived(lightsWith(swatch.id, ledfx.virtuals).toSorted(byName));
	const summary = $derived(
		lights.length === 0
			? m.swatch_card_unused()
			: m.swatch_card_on({ names: listed(lights.map(({ name }) => name)) })
	);
	const others = $derived(
		ledfx.palette[kind].filter(({ id }) => id !== swatch.id).map(({ name }) => name)
	);

	async function rename(name: string) {
		await ledfx.api.updateSwatch(kind, swatch.id, { name });
	}
	let use = $state.raw<SwatchUse>();
	const isUsed = $derived(!!use && Object.values(use).some(({ length }) => length > 0));
	async function askToRemove() {
		use = undefined;
		removing = true;
		// Without an answer it can still be tried: LedFx removes none that is in use.
		use = await ledfx.api.swatchUse(kind, swatch.id).catch(() => undefined);
	}
</script>

<StartCard name={swatch.name} {summary} edit={() => (changing = true)}>
	<div class="h-full" style:background={backgroundOf(swatch.css)}></div>
	{#snippet menu()}
		<DropdownMenu.Item onSelect={() => (renaming = true)}>
			{m.action_rename_more()}
		</DropdownMenu.Item>
		<DropdownMenu.Item variant="destructive" onSelect={askToRemove}>
			{m.action_remove_more()}
		</DropdownMenu.Item>
	{/snippet}
</StartCard>

<SwatchDialog bind:open={changing} {kind} {swatch} {lights} />
<NameDialog
	bind:open={renaming}
	title={m.action_rename_name({ name: swatch.name })}
	initial={swatch.name}
	taken={others}
	save={rename}
/>
<ConfirmDialog
	bind:open={removing}
	title={m.remove_title({ name: swatch.name })}
	description={isUsed ? m.swatch_card_in_use() : m.swatch_card_gone()}
	canConfirm={!isUsed}
	confirm={() => ledfx.api.removeSwatch(kind, swatch.id)}
>
	{#if use && isUsed}<SwatchUseList {use} />{/if}
</ConfirmDialog>
