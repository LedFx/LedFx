<!-- A row of a list that opens in place. What is in it is there only while it is open. -->
<script lang="ts">
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import type { Snippet } from 'svelte';
	import * as Collapsible from '$lib/components/ui/collapsible';

	interface Props {
		/** What it is called, in every language. */
		name: string;
		/** Beside the name, such as a version. */
		detail?: string | null;
		/** At the end of the row. */
		note?: string | null;
		open?: boolean;
		children: Snippet;
	}
	let { name, detail, note, open = $bindable(false), children }: Props = $props();
</script>

<Collapsible.Root bind:open>
	<Collapsible.Trigger
		class="flex min-h-12 w-full items-center gap-2 px-4 py-2 text-left text-sm hover:bg-accent focus-visible:bg-accent [&[data-state=open]_svg]:rotate-90"
	>
		<ChevronRightIcon
			class="size-4 shrink-0 text-muted-foreground transition-transform"
			aria-hidden="true"
		/>
		<span class="flex min-w-0 flex-1 flex-wrap justify-between gap-x-4" translate="no">
			<span class="min-w-0 wrap-anywhere">
				<span class="font-medium">{name}</span>
				{#if detail}<span class="text-muted-foreground tabular-nums">{detail}</span>{/if}
			</span>
			{#if note}<span class="text-muted-foreground">{note}</span>{/if}
		</span>
	</Collapsible.Trigger>
	<Collapsible.Content>
		{#if open}<div class="grid gap-3 px-4 pt-1 pb-4 text-sm">{@render children()}</div>{/if}
	</Collapsible.Content>
</Collapsible.Root>
