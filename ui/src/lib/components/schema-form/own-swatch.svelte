<!-- Keeps a colour or gradient under a name, changes one of your own, or removes it. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import type { Swatch, SwatchKind } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { Input } from '$lib/components/ui/input';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { Submission } from '$lib/state/submission.svelte';
	import { isSameName } from '$lib/text';
	import ErrorText from '../error-text.svelte';
	import SwatchRemove from '../swatch-remove.svelte';
	import { swatchOf } from './palette';

	interface Props {
		kind: SwatchKind;
		value: unknown;
		/** What the value looks like. */
		css: string;
		/** The one of your own that this was made from. */
		from?: Swatch;
		onchange: (value: unknown) => unknown;
	}
	let { kind, value, css, from, onchange }: Props = $props();
	const ledfx = useLedFx();

	let typed = $state<string>();
	const name = $derived(typed ?? from?.name ?? '');
	const submission = new Submission();
	const saved = $derived(ledfx.palette[kind]);
	const chosen = $derived(swatchOf(value, saved));
	const namesake = $derived(saved.find((swatch) => isSameName(swatch.name, name)));

	const keep = () =>
		submission.run(async () => {
			const kept = await (namesake
				? ledfx.api.updateSwatch(kind, namesake.id, { css })
				: ledfx.api.addSwatch(kind, name.trim(), css));
			await onchange(kept.id);
			typed = undefined;
		});

	/** Kept while the dialog is up: once removed, no saved one is chosen. */
	let asked = $state.raw<Swatch>();
	let removing = $state(false);
	function askToRemove(swatch: Swatch) {
		asked = swatch;
		removing = true;
	}
</script>

{#if !chosen}
	<!-- Not a form: it stands inside one. -->
	<div class="flex gap-2">
		<Input
			bind:value={() => name, (entered) => (typed = entered)}
			aria-label={kind === 'colors' ? m.own_swatch_name_colour() : m.own_swatch_name_gradient()}
			placeholder={m.own_swatch_name()}
			autocomplete="off"
			class="h-8 min-w-0 flex-1"
			oninput={(event) => event.stopPropagation()}
		/>
		<Button
			variant="outline"
			disabled={submission.busy || namesake?.builtin || name.trim() === ''}
			onclick={keep}
		>
			{namesake && !namesake.builtin ? m.action_replace() : m.own_swatch_keep()}
		</Button>
	</div>
	{#if namesake && !namesake.builtin}
		<p class="text-xs text-muted-foreground">
			{m.own_swatch_changes({ name: namesake.name })}
		</p>
	{/if}
	<ErrorText message={namesake?.builtin ? m.shared_name_taken() : submission.problem} />
{:else if !chosen.builtin}
	<Button
		variant="ghost"
		class="justify-start text-muted-foreground"
		onclick={() => askToRemove(chosen)}
	>
		<Trash2Icon />{m.own_swatch_remove({ name: chosen.name })}
	</Button>
{/if}

{#if asked}
	{@const { id } = asked}
	<SwatchRemove
		bind:open={removing}
		{kind}
		swatch={asked}
		hold={value === id ? (isHeld) => onchange(isHeld ? id : css) : undefined}
	/>
{/if}
