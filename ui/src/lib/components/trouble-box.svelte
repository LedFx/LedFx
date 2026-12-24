<!-- What is wrong with a device, a bridge or a connection, above what is on its page. -->
<script lang="ts">
	import type { Snippet } from 'svelte';
	import type { HTMLAttributes } from 'svelte/elements';

	let {
		class: className,
		children,
		...rest
	}: HTMLAttributes<HTMLDivElement> & { children: Snippet } = $props();
</script>

<div
	role="status"
	{...rest}
	class={['rounded-xl border border-destructive/40 bg-card p-4 text-sm md:px-5', className]}
>
	{@render children()}
</div>
