<!-- A search on a button, and what answers it. -->
<script lang="ts" generics="Found">
	import RadarIcon from '@lucide/svelte/icons/radar';
	import type { Snippet } from 'svelte';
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
		keyOf: (found: Found) => string;
		search: () => Promise<void>;
		row: Snippet<[Found]>;
		/** What to search with, such as an address. Enter in it searches. */
		children?: Snippet;
	}
	let {
		title,
		about,
		nothing,
		found,
		failures = [],
		keyOf,
		search,
		row,
		children
	}: Props = $props();
	const request = new Submission();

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
			<Button type="submit" size="lg" disabled={request.busy}>
				<RadarIcon class={[request.busy && 'motion-safe:animate-pulse']} />
				{request.busy
					? m.find_panel_searching()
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
		{#if found?.length === 0 && !request.busy && !request.problem && failures.length === 0}
			<p class="mt-3 text-sm">{nothing}</p>
		{/if}
	</div>
	{#if found && found.length > 0}
		<ul class="mt-4 divide-y border-t" aria-label={m.find_panel_found()}>
			{#each found as each (keyOf(each))}{@render row(each)}{/each}
		</ul>
	{/if}
</section>
