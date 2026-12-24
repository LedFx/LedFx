<!-- A few to choose from by their pictures. -->
<script lang="ts" generics="Value">
	import type { Snippet } from 'svelte';

	interface Props {
		legend: string;
		options: { value: Value; label: string }[];
		/** Which is chosen. None is: a press is an answer. */
		isChosen?: (value: Value) => boolean;
		onchoose: (value: Value) => void;
		picture: Snippet<[Value]>;
		class?: string;
	}
	let { legend, options, isChosen, onchoose, picture, class: className }: Props = $props();
</script>

<fieldset>
	<legend class="mb-2 text-sm font-medium">{legend}</legend>
	<div class={['grid gap-2', className]}>
		{#each options as { value, label } (label)}
			<button
				type="button"
				aria-pressed={isChosen?.(value)}
				class="grid content-start gap-1.5 rounded-lg border p-1.5 text-xs text-muted-foreground hover:border-ring aria-pressed:border-primary aria-pressed:text-foreground aria-pressed:ring-1 aria-pressed:ring-primary"
				onclick={() => onchoose(value)}
			>
				{@render picture(value)}
				{label}
			</button>
		{/each}
	</div>
</fieldset>
