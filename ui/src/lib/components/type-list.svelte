<!-- The types that something can be added as, each a link to its form. -->
<script lang="ts">
	import PageSection from './page-section.svelte';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import type { Component, Snippet } from 'svelte';
	import { Badge } from '$lib/components/ui/badge';
	import { m } from '$lib/paraglide/messages.js';
	import { byName } from '$lib/text';

	interface Type {
		id: string;
		name: string;
		summary?: string;
		Icon?: Component;
		/** What to know about it when choosing, such as how many there are. */
		note?: string;
	}
	interface Props {
		types: Type[];
		to: (id: string) => string;
		/** Said when there is none. */
		none?: Snippet;
		/** Above the list, such as a search. */
		children?: Snippet;
	}
	let { types, to, none, children }: Props = $props();
</script>

<PageSection title={m.shared_choose_type()}>
	{@render children?.()}
	<ul class="divide-y overflow-hidden panel">
		{#each types.toSorted(byName) as { id, name, summary, Icon, note } (id)}
			<li>
				<a
					href={to(id)}
					class="flex min-h-11 items-center gap-4 px-4 py-2 text-sm hover:bg-accent focus-visible:bg-accent"
				>
					{#if Icon}
						<span
							class="grid size-10 shrink-0 place-content-center rounded-lg bg-secondary [&>svg]:size-5"
						>
							<Icon />
						</span>
					{/if}
					<span class="min-w-0 flex-1">
						<span class="flex flex-wrap items-center gap-x-2 font-medium">
							{name}
							{#if note}<Badge variant="outline" class="text-muted-foreground">{note}</Badge>{/if}
						</span>
						{#if summary}<span class="block text-muted-foreground">{summary}</span>{/if}
					</span>
					<ChevronRightIcon class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
				</a>
			</li>
		{:else}
			<li class="p-4">{@render none?.()}</li>
		{/each}
	</ul>
</PageSection>
