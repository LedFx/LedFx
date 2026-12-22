<!-- Removes what a page is about, and leaves the page. -->
<script lang="ts">
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import type { Snippet } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { Button } from '$lib/components/ui/button';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo } from '$lib/router.svelte';
	import ConfirmDialog from './confirm-dialog.svelte';

	interface Props {
		name: string;
		description: string;
		remove: () => Promise<void>;
		/** The page to go to. */
		next: Parameters<typeof goTo>[0];
		/** What else goes. */
		children?: Snippet;
	}
	let { name, description, remove, next, children }: Props = $props();

	let open = $state(false);

	async function confirm() {
		const removed = name; // gone from the page once it is removed
		await remove();
		goTo(next, { replace: true });
		toast.success(m.remove_done({ name: removed }));
	}
</script>

<Button variant="destructive" size="lg" onclick={() => (open = true)}>
	<Trash2Icon />{m.action_remove()}
</Button>
<ConfirmDialog bind:open title={m.remove_title({ name })} {description} {confirm} {children} />
