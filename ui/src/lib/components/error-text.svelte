<!-- Why something was refused. Nothing without a message, but a message that is over leaves its room. -->
<script lang="ts">
	import type { HTMLAttributes } from 'svelte/elements';

	let {
		message,
		over,
		class: className,
		...rest
	}: HTMLAttributes<HTMLParagraphElement> & {
		message?: string;
		/** What it said until LedFx was back: `Submission.over`. */
		over?: string;
	} = $props();
</script>

{#if message}
	<p role="alert" {...rest} class={['text-sm font-medium text-destructive', className]}>
		{message}
	</p>
{:else if over}
	<p class={['invisible text-sm font-medium', className]}>{over}</p>
{/if}
