<!-- Something that a search found, to add. -->
<script lang="ts">
	import type { Snippet } from 'svelte';
	import { Badge } from '$lib/components/ui/badge';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { Submission } from '$lib/state/submission.svelte';
	import ErrorText from './error-text.svelte';

	interface Props {
		name: string;
		/** What kind of thing it is, where one search finds several. */
		kind?: string;
		address: string;
		/** LedFx has it already: the page it is on. */
		to?: string;
		add: () => Promise<void>;
		/** A choice about how it is added. Not for one that LedFx has. */
		children?: Snippet;
	}
	let { name, kind, address, to, add, children }: Props = $props();
	const submission = new Submission();
</script>

<li class="py-2 text-sm">
	<div class="flex min-h-9 items-center justify-between gap-3">
		<div class="min-w-0">
			<p class="flex items-center gap-2 font-medium">
				<span class="truncate">{name}</span>
				{#if kind}<Badge variant="outline">{kind}</Badge>{/if}
			</p>
			<p class="truncate text-muted-foreground">{address}</p>
		</div>
		{#if to}
			<a href={to} class="shrink-0 text-link" aria-label={m.found_row_open_name({ name })}>
				{m.found_row_open()}
			</a>
		{:else}
			<Button
				variant="outline"
				disabled={submission.busy}
				onclick={() => submission.run(add)}
				aria-label={submission.busy
					? m.found_row_adding_name({ name })
					: m.action_add_name({ name })}
			>
				{submission.busy ? m.found_row_adding() : m.action_add()}
			</Button>
		{/if}
	</div>
	{#if !to}{@render children?.()}{/if}
	<ErrorText message={submission.problem} class="mt-1" />
</li>
