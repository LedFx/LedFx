<!-- A button that shows only an icon. -->
<script lang="ts">
	import type { Component } from 'svelte';
	import { Button, type ButtonProps } from '$lib/components/ui/button';

	interface Props extends Omit<ButtonProps, 'children' | 'title' | 'size' | 'variant'> {
		/** What screen readers say. */
		label: string;
		/** What shows on hover, where it can be shorter. */
		title?: string;
		icon: Component;
		size?: 'icon' | 'icon-lg';
	}
	let { label, title = label, icon: Icon, size = 'icon', ...rest }: Props = $props();
</script>

<Button {...rest} variant="ghost" {size} aria-label={label} {title}>
	<Icon />
</Button>
