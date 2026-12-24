<script lang="ts">
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import type { Snippet } from 'svelte';
	import { m } from '$lib/paraglide/messages.js';

	interface Props {
		title: string;
		summary?: string;
		/** The page above this one, which the link over the title leads to. */
		back?: { to: string; label: string };
		/** The actions. */
		children?: Snippet;
	}
	let { title, summary, back, children }: Props = $props();
</script>

<svelte:head><title>{m.page_header_title({ title })}</title></svelte:head>

{#if back}
	<a
		href={back.to}
		class="mb-2 -ml-1 inline-flex max-w-full items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
	>
		<ChevronLeftIcon class="size-4 shrink-0" aria-hidden="true" />
		<span class="truncate">{back.label}</span>
	</a>
{/if}

<div class="mb-5 flex flex-wrap items-center gap-x-4 gap-y-2">
	<!-- On a phone the actions go below, and a long name takes a second line. It is never cut. -->
	<div class="min-w-56 flex-1">
		<h1 tabindex="-1" class="text-2xl font-semibold tracking-tight wrap-anywhere">{title}</h1>
		{#if summary}<p class="mt-0.5 text-sm wrap-anywhere text-muted-foreground">{summary}</p>{/if}
	</div>
	{#if children}
		<div class="flex flex-wrap items-center gap-x-4 gap-y-2">{@render children()}</div>
	{/if}
</div>
