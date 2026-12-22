<!-- Why something was refused. Nothing without a message. -->
<script lang="ts">
	let { message, class: className }: { message?: string; class?: string } = $props();
</script>

{#if message}
	<p role="alert" class={['text-sm font-medium text-destructive', className]}>{message}</p>
{/if}
