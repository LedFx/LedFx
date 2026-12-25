<!-- Asks before something that LedFx has stored is removed, and says when it is. -->
<script lang="ts">
	import type { Snippet } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { m } from '$lib/paraglide/messages.js';
	import { goTo, router } from '$lib/router.svelte';
	import ConfirmDialog from './confirm-dialog.svelte';

	interface Props {
		open: boolean;
		name: string;
		description: string;
		remove: () => Promise<void>;
		/** The page to go to, when this one is about what is removed. */
		next?: Parameters<typeof goTo>[0];
		canConfirm?: boolean;
		/** Once it has faded. */
		onclosed?: () => void;
		/** What else goes. */
		children?: Snippet;
	}
	let {
		open = $bindable(),
		name,
		description,
		remove,
		next,
		canConfirm,
		onclosed,
		children
	}: Props = $props();

	async function confirm() {
		// Both gone from the page once it is removed.
		const [removed, then] = [name, next];
		const from = router.current;
		await remove();
		if (then) goTo(then, { replace: true, from });
		toast.success(m.remove_done({ name: removed }));
	}
</script>

<ConfirmDialog
	bind:open
	title={m.remove_title({ name })}
	{description}
	{canConfirm}
	{confirm}
	{onclosed}
	{children}
/>
