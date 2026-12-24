<!-- Why something was refused. Nothing without a message. -->
<script lang="ts">
	import type { HTMLAttributes } from 'svelte/elements';

	let {
		message,
		class: className,
		...rest
	}: HTMLAttributes<HTMLParagraphElement> & { message?: string } = $props();
</script>

{#if message}
	<p role="alert" {...rest} class={['text-sm font-medium text-destructive', className]}>
		{message}
	</p>
{/if}
