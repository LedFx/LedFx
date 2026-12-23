<!-- A search on a button, and what answers it. -->
<script lang="ts" generics="Found">
	import RadarIcon from '@lucide/svelte/icons/radar';
	import { onMount, type Snippet } from 'svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { Submission } from '$lib/state/submission.svelte';
	import ErrorText from './error-text.svelte';

	interface Props {
		title: string;
		about: string;
		/** When nothing answered. */
		nothing: string;
		/** Undefined until the first search. */
		found: Found[] | undefined;
		/** Parts of the search that failed, one line each. */
		failures?: string[];
		/** What else to look at when nothing answered, one line each. */
		hints?: string[];
		/** What may keep it from finding anything. */
		note?: string | null;
		/** One runs that nobody here started. */
		isSearching?: boolean;
		/** The search is a second way: what is found matters more than its button. */
		isAside?: boolean;
		/** What the button says then. */
		again?: string;
		/** Not only on the button: it asks something of the user's own, not the network. */
		searchesAtOnce?: boolean;
		keyOf: (found: Found) => string;
		search: () => Promise<void>;
		row: Snippet<[Found]>;
		/** What to search with, such as an address. Enter in it searches. */
		children?: Snippet;
		/** Below what was found. */
		footer?: Snippet;
	}
	let {
		title,
		about,
		nothing,
		found,
		failures = [],
		hints = [],
		note,
		isSearching = false,
		isAside = false,
		again = m.find_panel_search_now(),
		searchesAtOnce = false,
		keyOf,
		search,
		row,
		children,
		footer
	}: Props = $props();
	const request = new Submission();
	const searches = $derived(request.busy || isSearching);
	onMount(() => {
		if (searchesAtOnce) void request.run(search);
	});

	function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!request.busy) void request.run(search);
	}
</script>

<!-- min-w-0: in Safari a long name in a row would otherwise widen the page, though it is cut off. -->
<section aria-labelledby="find" class="min-w-0 panel p-4 md:p-5">
	<form novalidate onsubmit={submit}>
		<div class="flex flex-wrap items-center gap-4">
			<div class="min-w-48 flex-1">
				<h2 id="find" class="font-medium">{title}</h2>
				<p class="text-sm text-muted-foreground">{about}</p>
			</div>
			{#if children}<div class="basis-full">{@render children()}</div>{/if}
			<Button type="submit" size="lg" variant={isAside ? 'outline' : 'default'} disabled={searches}>
				<RadarIcon class={[searches && 'motion-safe:animate-pulse']} />
				{searches
					? m.find_panel_searching()
					: isAside
						? again
						: found
							? m.find_panel_search_again()
							: m.action_search()}
			</Button>
		</div>
	</form>
	<ErrorText message={request.problem} class="mt-3" />
	<div role="status">
		{#each failures as failure (failure)}
			<p class="mt-3 text-sm text-destructive">{failure}</p>
		{/each}
		{#if note}<p class="mt-3 text-sm">{note}</p>{/if}
		{#if found?.length === 0 && !searches && !request.problem && failures.length === 0}
			<p class="mt-3 text-sm">{nothing}</p>
			{#each hints as hint (hint)}
				<p class="mt-1 text-sm text-muted-foreground">{hint}</p>
			{/each}
		{/if}
	</div>
	{#if found && found.length > 0}
		<ul class="mt-4 divide-y border-t" aria-label={m.find_panel_found()}>
			{#each found as each (keyOf(each))}{@render row(each)}{/each}
		</ul>
	{/if}
	{@render footer?.()}
</section>
