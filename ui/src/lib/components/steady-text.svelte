<!--
	A text that changes by itself, such as when a light goes on. It has room enough for each text that can
	take its place, so that nothing around it moves.
-->
<script lang="ts">
	import type { Snippet } from 'svelte';
	import type { ClassValue } from 'svelte/elements';

	interface Props {
		/** What it can say instead. */
		others: readonly string[];
		class?: ClassValue;
		children: Snippet;
	}
	let { others, class: className, children }: Props = $props();
</script>

<!-- All of them lie in the same place. The others are drawn by CSS, so nobody finds or reads them. -->
<span class={['grid *:min-w-0 *:[grid-area:1/1]', className]}>
	{#each others as text, i (i)}
		<span class="invisible before:content-[attr(data-text)]" data-text={text} aria-hidden="true"
		></span>
	{/each}
	<span>{@render children()}</span>
</span>
