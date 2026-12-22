<!-- The types that something can be added as, each a link to its form. -->
<script lang="ts">
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import type { Snippet } from 'svelte';
	import { m } from '$lib/paraglide/messages.js';

	interface Props {
		types: { id: string; name: string; summary?: string }[];
		to: (id: string) => string;
		/** Said when there is none. */
		none?: string;
		/** Above the list, such as a search. */
		children?: Snippet;
	}
	let { types, to, none, children }: Props = $props();
</script>

<section aria-labelledby="types">
	<h2 id="types" class="mb-3 font-medium">{m.shared_choose_type()}</h2>
	{@render children?.()}
	<ul class="divide-y overflow-hidden panel">
		{#each types as { id, name, summary } (id)}
			<li>
				<a
					href={to(id)}
					class="flex min-h-11 items-center justify-between gap-4 px-4 py-2 text-sm hover:bg-accent focus-visible:bg-accent"
				>
					<span>
						<span class="block font-medium">{name}</span>
						{#if summary}<span class="block text-muted-foreground">{summary}</span>{/if}
					</span>
					<ChevronRightIcon class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
				</a>
			</li>
		{:else}
			<li class="p-4 text-sm text-muted-foreground">{none}</li>
		{/each}
	</ul>
</section>
