<!-- What can be done with a thing as a whole, behind “⋯”, always in this order. -->
<script lang="ts">
	import EllipsisIcon from '@lucide/svelte/icons/ellipsis';
	import { Button } from '$lib/components/ui/button';
	import * as DropdownMenu from '$lib/components/ui/dropdown-menu';
	import { m } from '$lib/paraglide/messages.js';

	interface Props {
		/** What the menu is about. */
		name: string;
		change?: () => void;
		/** Where “Change…” says too little. */
		changeLabel?: string;
		/** It can't be changed now. */
		cantChange?: boolean;
		rename?: () => void;
		/** Chooses a picture for it. */
		picture?: () => void;
		/** Copies the link to nothing but its picture. */
		copyLink?: () => void;
		duplicate?: () => void;
		remove?: () => void;
		class?: string;
	}
	let {
		name,
		change,
		changeLabel = m.action_change_more(),
		cantChange,
		rename,
		picture,
		copyLink,
		duplicate,
		remove,
		class: className
	}: Props = $props();
</script>

<DropdownMenu.Root>
	<DropdownMenu.Trigger>
		{#snippet child({ props })}
			<Button
				{...props}
				variant="ghost"
				size="icon-lg"
				class={['text-muted-foreground', className]}
				aria-label={m.shared_more_for({ name })}
			>
				<EllipsisIcon />
			</Button>
		{/snippet}
	</DropdownMenu.Trigger>
	<DropdownMenu.Content align="end" class="w-56">
		{#if change}
			<DropdownMenu.Item disabled={cantChange} onSelect={change}>{changeLabel}</DropdownMenu.Item>
		{/if}
		{#if rename}
			<DropdownMenu.Item onSelect={rename}>{m.action_rename_more()}</DropdownMenu.Item>
		{/if}
		{#if picture}
			<DropdownMenu.Item onSelect={picture}>{m.action_picture_more()}</DropdownMenu.Item>
		{/if}
		{#if copyLink}
			<DropdownMenu.Item onSelect={copyLink}>{m.more_menu_copy_link()}</DropdownMenu.Item>
		{/if}
		{#if duplicate}
			<DropdownMenu.Item onSelect={duplicate}>{m.action_duplicate_more()}</DropdownMenu.Item>
		{/if}
		{#if remove}
			<DropdownMenu.Item variant="destructive" onSelect={remove}>
				{m.action_remove_more()}
			</DropdownMenu.Item>
		{/if}
	</DropdownMenu.Content>
</DropdownMenu.Root>
