<!--
	Something with a picture and a name. Press it to start it, change it or open its page; what else
	it can do is in its menu.
-->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';
	import CheckIcon from '@lucide/svelte/icons/check';
	import type { ComponentProps, Snippet } from 'svelte';
	import { Starting } from '$lib/state/starting.svelte';
	import MoreMenu from './more-menu.svelte';

	interface Props {
		name: string;
		summary: string;
		/** It is what happens now. */
		current?: boolean;
		start?: () => Promise<void>;
		/** What a message says when LedFx refuses. */
		failure?: string;
		/** Opens a dialog about it, for one that can't be started. */
		edit?: () => void;
		/** The address of its page, for one that can't be started. */
		to?: string;
		/** The picture. */
		children: Snippet;
		/** What its menu offers. */
		menu: Omit<ComponentProps<typeof MoreMenu>, 'name' | 'class'>;
	}
	let {
		name,
		summary,
		current = false,
		start,
		failure = m.shared_not_started({ name }),
		edit,
		to,
		children,
		menu
	}: Props = $props();

	const COVER = 'truncate text-left outline-none after:absolute after:inset-0';
	const starting = new Starting();
</script>

<article
	aria-busy={starting.busy}
	class={[
		'relative overflow-hidden panel transition-colors focus-within:border-ring hover:border-ring aria-busy:animate-pulse',
		current && 'border-primary ring-1 ring-primary'
	]}
>
	<div class="h-20 bg-stage">{@render children()}</div>
	<div class="flex items-center gap-2 border-t py-3 pr-2 pl-4">
		<div class="min-w-0 flex-1">
			<h3 class="flex items-center gap-1.5 font-medium">
				<!-- This covers the card; the menu lies above it. -->
				{#if start}
					<button
						type="button"
						aria-pressed={current}
						class={COVER}
						onclick={() => starting.run(failure, start)}
					>
						{name}
					</button>
				{:else if edit}
					<button type="button" aria-haspopup="dialog" class={COVER} onclick={edit}>
						{name}
					</button>
				{:else}
					<a href={to} class={COVER}>{name}</a>
				{/if}
				{#if current}
					<CheckIcon class="size-4 shrink-0 text-primary-strong" aria-hidden="true" />
				{/if}
			</h3>
			<p class="truncate text-sm text-muted-foreground" title={summary}>{summary}</p>
		</div>
		<MoreMenu {name} class="relative" change={edit} {...menu} />
	</div>
</article>
