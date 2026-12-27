<!-- A part that is closed until somebody opens it. The arrow before its title says so. -->
<script lang="ts">
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import type { Snippet } from 'svelte';
	import type { ClassValue } from 'svelte/elements';
	import * as Collapsible from '$lib/components/ui/collapsible';

	interface Props {
		title: string;
		open?: boolean;
		class?: ClassValue;
		titleClass?: ClassValue;
		contentClass?: ClassValue;
		children: Snippet;
	}
	let {
		title,
		open = $bindable(false),
		class: className,
		titleClass,
		contentClass,
		children
	}: Props = $props();
</script>

<Collapsible.Root bind:open class={className}>
	<Collapsible.Trigger
		class={[
			'flex w-full items-center gap-1.5 text-sm [&[data-state=open]_svg]:rotate-90',
			titleClass ?? 'font-medium text-muted-foreground hover:text-foreground'
		]}
	>
		<ChevronRightIcon class="size-4 transition-transform" aria-hidden="true" />
		{title}
	</Collapsible.Trigger>
	<Collapsible.Content class={contentClass}>{@render children()}</Collapsible.Content>
</Collapsible.Root>
