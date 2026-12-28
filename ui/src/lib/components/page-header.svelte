<script lang="ts">
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import { untrack, type Snippet } from 'svelte';
	import { m } from '$lib/paraglide/messages.js';
	import StatusText from './status-text.svelte';

	interface Props {
		title: string;
		summary?: string;
		/** How it is now, on a row of its own: a word that changes moves nothing beside it. */
		status?: Snippet;
		/** What is wrong now. It takes the place of the summary, which keeps its room. */
		trouble?: string;
		/** The page above this one, which the link over the title leads to. */
		back?: { to: string; label: string };
		/** The actions. */
		children?: Snippet;
	}
	let { title, summary, status, trouble, back, children }: Props = $props();
	/** Its lines keep their room. What comes later has one, until the next visit. */
	const atFirst = untrack(() => trouble);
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
		{#if summary}
			<div class="mt-0.5 in-turns text-sm">
				<p class={['wrap-anywhere text-muted-foreground', trouble && 'invisible']}>{summary}</p>
				{#if atFirst}
					<div class="invisible" aria-hidden="true"><StatusText tone="bad" text={atFirst} /></div>
				{/if}
				{#if trouble}
					<div class={[trouble !== atFirst && 'truncate']}>
						<StatusText tone="bad" text={trouble} />
					</div>
				{/if}
			</div>
		{/if}
		{#if status}<div class="mt-0.5 min-h-5">{@render status()}</div>{/if}
	</div>
	{#if children}
		<div class="flex flex-wrap items-center gap-x-4 gap-y-2">{@render children()}</div>
	{/if}
</div>
