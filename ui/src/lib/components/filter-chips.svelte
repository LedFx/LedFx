<!-- A row of chips to show only one kind of thing, or all. -->
<script lang="ts">
	import { m } from '$lib/paraglide/messages.js';

	interface Props {
		label: string;
		options: readonly string[];
		/** None: all. */
		value?: string;
	}
	let { label, options, value = $bindable() }: Props = $props();
</script>

<!-- On a phone the row scrolls sideways, to the edge of the screen. -->
<div
	role="group"
	aria-label={label}
	class="-mx-4 flex [scrollbar-width:none] gap-1.5 overflow-x-auto px-4 py-0.5 md:mx-0 md:flex-wrap md:px-0"
>
	{#each [undefined, ...options] as option (option)}
		<button
			type="button"
			aria-pressed={value === option}
			class="h-10 shrink-0 rounded-full border px-3 text-sm text-muted-foreground hover:text-foreground aria-pressed:border-transparent aria-pressed:bg-foreground aria-pressed:text-background md:h-8"
			onclick={() => (value = option)}
		>
			{option ?? m.filter_chips_all()}
		</button>
	{/each}
</div>
