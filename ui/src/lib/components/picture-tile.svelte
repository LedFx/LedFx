<!-- A picture with a name, to choose one of many by its looks. -->
<script lang="ts">
	import CheckIcon from '@lucide/svelte/icons/check';
	import type { Snippet } from 'svelte';

	interface Props {
		name: string;
		/** What it is, when somebody points at it. */
		about?: string;
		/** None for a tile that only does something. */
		current?: boolean;
		/** It is on its way. */
		starting?: boolean;
		/** A second line. */
		note?: string;
		small?: boolean;
		onclick: () => void;
		/** The picture. */
		children?: Snippet;
	}
	let {
		name,
		about,
		current,
		starting = false,
		note,
		small = false,
		onclick,
		children
	}: Props = $props();
</script>

<button
	type="button"
	title={about}
	aria-pressed={current}
	aria-busy={starting}
	class={[
		'overflow-hidden border bg-card text-left font-medium hover:border-ring aria-busy:animate-pulse aria-pressed:border-primary aria-pressed:ring-1 aria-pressed:ring-primary',
		small ? 'rounded-md text-xs' : 'rounded-lg text-sm'
	]}
	{onclick}
>
	{@render children?.()}
	<span class={['flex items-center gap-1', small ? 'min-h-8 px-2' : 'min-h-9 px-2.5 py-1.5']}>
		<span class="min-w-0 flex-1">
			<span class="block truncate" title={about ? undefined : name}>{name}</span>
			{#if note}
				<span class="block truncate text-xs font-normal text-muted-foreground" title={note}>
					{note}
				</span>
			{/if}
		</span>
		{#if current}
			<CheckIcon class="size-[1.15em] shrink-0 text-primary-strong" aria-hidden="true" />
		{/if}
	</span>
</button>
