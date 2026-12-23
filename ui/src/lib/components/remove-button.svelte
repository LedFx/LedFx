<!-- Removes what a page is about, and leaves the page. -->
<script lang="ts">
	import EllipsisIcon from '@lucide/svelte/icons/ellipsis';
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import type { Snippet } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { Button } from '$lib/components/ui/button';
	import * as DropdownMenu from '$lib/components/ui/dropdown-menu';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo } from '$lib/router.svelte';
	import ConfirmDialog from './confirm-dialog.svelte';

	interface Props {
		name: string;
		description: string;
		remove: () => Promise<void>;
		/** The page to go to. */
		next: Parameters<typeof goTo>[0];
		/** Behind "…", on a page that is for something else. */
		inMenu?: boolean;
		/** What else goes. */
		children?: Snippet;
	}
	let { name, description, remove, next, inMenu = false, children }: Props = $props();

	let open = $state(false);

	async function confirm() {
		const removed = name; // gone from the page once it is removed
		await remove();
		goTo(next, { replace: true });
		toast.success(m.remove_done({ name: removed }));
	}
</script>

{#if inMenu}
	<DropdownMenu.Root>
		<DropdownMenu.Trigger>
			{#snippet child({ props })}
				<Button
					{...props}
					variant="ghost"
					size="icon-lg"
					class="text-muted-foreground"
					aria-label={m.shared_more_for({ name })}
				>
					<EllipsisIcon />
				</Button>
			{/snippet}
		</DropdownMenu.Trigger>
		<DropdownMenu.Content align="end" class="w-56">
			<DropdownMenu.Item variant="destructive" onSelect={() => (open = true)}>
				{m.action_remove_more()}
			</DropdownMenu.Item>
		</DropdownMenu.Content>
	</DropdownMenu.Root>
{:else}
	<Button variant="destructive" size="lg" onclick={() => (open = true)}>
		<Trash2Icon />{m.action_remove()}
	</Button>
{/if}
<ConfirmDialog bind:open title={m.remove_title({ name })} {description} {confirm} {children} />
