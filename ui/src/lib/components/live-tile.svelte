<!-- A big button with a picture, to hit without looking closely. -->
<script lang="ts">
	import CheckIcon from '@lucide/svelte/icons/check';
	import type { Snippet } from 'svelte';
	import { m } from '$lib/paraglide/messages.js';
	import { attempt } from '$lib/state/attempt';

	interface Props {
		name: string;
		/** It is what happens now. */
		current: boolean;
		start: () => Promise<void>;
		/** The picture. */
		children: Snippet;
	}
	let { name, current, start, children }: Props = $props();
</script>

<button
	type="button"
	aria-pressed={current}
	class="flex h-28 w-full touch-manipulation flex-col overflow-hidden rounded-xl border-2 bg-card text-left select-none active:scale-[0.98] aria-pressed:border-primary md:h-36"
	onclick={() => attempt(m.shared_not_started({ name }), start)}
>
	<span class="block min-h-0 w-full flex-1 bg-stage">{@render children()}</span>
	<span class="flex min-h-12 w-full items-center gap-2 px-3 text-base font-medium">
		<span class="line-clamp-2 min-w-0 flex-1 leading-5 wrap-anywhere">{name}</span>
		{#if current}<CheckIcon class="size-5 shrink-0 text-primary-strong" aria-hidden="true" />{/if}
	</span>
</button>
