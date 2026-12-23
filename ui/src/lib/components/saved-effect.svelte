<!-- One of the effects that the person saved, with what can be done with it. -->
<script lang="ts">
	import CopyIcon from '@lucide/svelte/icons/copy';
	import LayersIcon from '@lucide/svelte/icons/layers';
	import PencilIcon from '@lucide/svelte/icons/pencil';
	import PlayIcon from '@lucide/svelte/icons/play';
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import { messageOf } from '$lib/api/errors';
	import type { SavedEffect } from '$lib/api/types';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { useLedFx } from '$lib/state/ledfx.svelte';
	import { freeName } from '$lib/text';
	import ConfirmDialog from './confirm-dialog.svelte';
	import ErrorText from './error-text.svelte';
	import IconButton from './icon-button.svelte';
	import NameDialog from './name-dialog.svelte';
	import UseList from './use-list.svelte';

	interface Props {
		effect: SavedEffect;
		/** The names that effects have, built-in ones too. */
		taken: string[];
		onrun: () => void;
		/** Opens what it is made of. */
		onchange: () => void;
	}
	let { effect, taken, onrun, onchange }: Props = $props();
	const ledfx = useLedFx();

	let dialog = $state<'rename' | 'duplicate' | 'remove'>();
	const show = (which: typeof dialog, open: boolean) => (dialog = open ? which : undefined);
	// Asked when the removal is, so that it is what LedFx has then.
	let use = $state.raw<Awaited<ReturnType<typeof ledfx.api.savedEffectUse>>>();
	let unread = $state<string>();
	const inUse = $derived(!!use && use.lights.length + use.scenes.length > 0);

	async function askToRemove() {
		use = unread = undefined;
		dialog = 'remove';
		try {
			use = await ledfx.api.savedEffectUse(effect.id);
		} catch (error) {
			unread = messageOf(error);
		}
	}
</script>

<div class="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border bg-card p-3">
	<div class="min-w-40 flex-1 wrap-anywhere">
		<h3 class="font-medium">{effect.name}</h3>
		{#if !effect.available}
			<p class="text-sm text-muted-foreground">{m.own_effects_unavailable()}</p>
			{#each effect.problems as problem, i (i)}
				<ErrorText message={problem.msg} />
			{/each}
		{/if}
	</div>
	<div class="flex flex-wrap items-center gap-1">
		{#if effect.available}
			<Button
				variant="outline"
				class="h-10 md:h-8"
				aria-label={m.own_effects_run_name({ name: effect.name })}
				onclick={onrun}
			>
				<PlayIcon />{m.own_effects_run()}
			</Button>
			<Button
				variant="outline"
				class="h-10 md:h-8"
				aria-label={m.own_effects_change_name({ name: effect.name })}
				onclick={onchange}
			>
				<LayersIcon />{m.action_change()}
			</Button>
		{/if}
		<IconButton
			label={m.action_rename_name({ name: effect.name })}
			title={m.action_rename()}
			icon={PencilIcon}
			onclick={() => (dialog = 'rename')}
		/>
		{#if effect.available}
			<IconButton
				label={m.action_duplicate_name({ name: effect.name })}
				title={m.action_duplicate()}
				icon={CopyIcon}
				onclick={() => (dialog = 'duplicate')}
			/>
		{/if}
		<IconButton
			label={m.action_remove_name({ name: effect.name })}
			title={m.action_remove()}
			icon={Trash2Icon}
			onclick={askToRemove}
		/>
	</div>
</div>

<NameDialog
	bind:open={() => dialog === 'rename', (open) => show('rename', open)}
	title={m.own_effects_rename_title()}
	initial={effect.name}
	taken={taken.filter((name) => name !== effect.name)}
	save={(name) => ledfx.api.changeSavedEffect(effect, { name })}
/>
<NameDialog
	bind:open={() => dialog === 'duplicate', (open) => show('duplicate', open)}
	title={m.own_effects_duplicate_title({ name: effect.name })}
	description={m.own_effects_duplicate_about()}
	initial={freeName(effect.name, taken)}
	{taken}
	save={async (name) => void (await ledfx.api.addSavedEffect(name, effect.definition))}
/>
<ConfirmDialog
	bind:open={() => dialog === 'remove', (open) => show('remove', open)}
	title={m.remove_title({ name: effect.name })}
	description={m.own_effects_remove_about()}
	canConfirm={!!use && !inUse}
	confirm={() => ledfx.api.removeSavedEffect(effect.id)}
>
	<ErrorText message={unread} />
	{#if inUse}
		<p class="text-sm">{m.own_effects_remove_in_use()}</p>
		<UseList use={use!} />
	{/if}
</ConfirmDialog>
