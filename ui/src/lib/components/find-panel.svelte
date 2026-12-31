<!-- A search on a button, and what answers it. -->
<script lang="ts" generics="Found extends { name: string }">
	import RadarIcon from '@lucide/svelte/icons/radar';
	import { onMount, type Snippet } from 'svelte';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { Submission } from '$lib/state/submission.svelte';
	import { keptOrder } from '$lib/text';
	import BusyText from './busy-text.svelte';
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
		note?: string | Snippet | null;
		/** One runs that nobody here started. */
		isSearching?: boolean;
		/** The page's main action is another one, so the button has an outline. */
		isAside?: boolean;
		/** Not only on the button: it asks something of the user's own, not the network. */
		searchesAtOnce?: boolean;
		/** Until somebody searches it is as high as what was found: nothing comes to it by itself. */
		isShort?: boolean;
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
		searchesAtOnce = false,
		isShort = false,
		keyOf,
		search,
		row,
		children,
		footer
	}: Props = $props();
	const request = new Submission();
	const searches = $derived(request.busy || isSearching);
	/** Somebody searched here. */
	let hasSearched = $state(false);
	/** Its room is there from the press on, so that what comes in it moves nothing below. */
	const hasRoom = $derived(hasSearched || (!isShort && (searches || found !== undefined)));
	const inOrder = keptOrder<Found>({ idOf: (each) => keyOf(each) });
	const rows = $derived(inOrder(found ?? []));

	function begin() {
		if (request.busy) return;
		hasSearched = true;
		void request.run(search);
	}
	onMount(() => {
		if (searchesAtOnce) begin();
	});

	function submit(event: SubmitEvent) {
		event.preventDefault();
		begin();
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
				<BusyText
					busy={searches}
					text={found ? m.find_panel_search_again() : m.action_search()}
					meanwhile={m.find_panel_searching()}
					others={[m.action_search(), m.find_panel_search_again()]}
				/>
			</Button>
		</div>
	</form>
	<!-- With the focus, so that the arrow keys scroll it. -->
	<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
	<div class={[hasRoom && 'mt-4 h-64 overflow-y-auto border-t']} tabindex={hasRoom ? 0 : undefined}>
		<ErrorText message={request.problem} over={request.over} class="mt-3" />
		<div role="status">
			{#each failures as failure (failure)}
				<ErrorText message={failure} class="mt-3" />
			{/each}
			{#if note}
				<p class="mt-3 text-sm">
					{#if typeof note === 'string'}{note}{:else}{@render note()}{/if}
				</p>
			{/if}
			{#if found?.length === 0 && !searches && !request.failed && failures.length === 0}
				<p class="mt-3 text-sm">{nothing}</p>
				{#each hints as hint (hint)}
					<p class="mt-1 text-sm text-muted-foreground">{hint}</p>
				{/each}
			{/if}
		</div>
		{#if rows.length > 0}
			<ul class={['divide-y', !hasRoom && 'mt-4 border-t']} aria-label={m.find_panel_found()}>
				{#each rows as each (keyOf(each))}{@render row(each)}{/each}
			</ul>
		{/if}
	</div>
	{@render footer?.()}
</section>
