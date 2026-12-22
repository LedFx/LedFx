<!-- Something that a search or LedFx itself found, and what can be done with it. -->
<script lang="ts">
	import type { Snippet } from 'svelte';
	import { Badge } from '$lib/components/ui/badge';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { Submission } from '$lib/state/submission.svelte';
	import ErrorText from './error-text.svelte';

	interface Props {
		name: string;
		/** What kind of thing it is, where there are several. */
		kind?: string;
		/** Where it is, for people to read. */
		address: string;
		/** LedFx has it already: the page it is on. */
		to?: string;
		/** What the button says: "Add", if nothing else. */
		action?: string;
		/** What the button does, or the page it leads to. */
		add: string | (() => Promise<void>);
		/** Offer it no more. */
		ignore?: () => Promise<void>;
		/** A choice about how it is added. Not for one that LedFx has. */
		children?: Snippet;
	}
	let { name, kind, address, to, action = m.action_add(), add, ignore, children }: Props = $props();
	const uid = $props.id();
	const submission = new Submission();

	/** As its button does. */
	export async function press(): Promise<void> {
		if (typeof add === 'function' && !to && !submission.busy) await submission.run(add);
	}
</script>

<!-- A button is read with the name of its row: "Add Desk lamp". -->
{#snippet button(what: string, text: string, props: object)}
	<Button {...props} id="{uid}-{what}" aria-labelledby="{uid}-{what} {uid}-name">{text}</Button>
{/snippet}

<li class="py-2 text-sm">
	<div class="flex min-h-9 flex-wrap items-center justify-between gap-x-3 gap-y-2">
		<div class="min-w-40 flex-1">
			<p class="flex items-center gap-2 font-medium">
				<span id="{uid}-name" class="truncate">{name}</span>
				{#if kind && kind !== name}<Badge variant="outline">{kind}</Badge>{/if}
			</p>
			<p class="truncate text-muted-foreground">{address}</p>
		</div>
		{#if to}
			<a
				href={to}
				class="shrink-0 text-link"
				id="{uid}-open"
				aria-labelledby="{uid}-open {uid}-name"
			>
				{m.found_row_open()}
			</a>
		{:else}
			<div class="flex shrink-0 gap-1">
				{#if ignore}
					{@render button('ignore', m.found_row_ignore(), {
						variant: 'ghost',
						class: 'text-muted-foreground',
						disabled: submission.busy,
						onclick: () => submission.run(ignore)
					})}
				{/if}
				{#if typeof add === 'string'}
					{@render button('add', action, { variant: 'outline', href: add })}
				{:else}
					{@render button('add', submission.busy ? m.found_row_adding() : action, {
						variant: 'outline',
						disabled: submission.busy,
						onclick: press
					})}
				{/if}
			</div>
		{/if}
	</div>
	{#if !to}{@render children?.()}{/if}
	<ErrorText message={submission.problem} class="mt-1" />
</li>
